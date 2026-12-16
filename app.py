"""Streamlit Frontend for the Direct-Career Medical & Academic Job Seeker."""

from __future__ import annotations

import base64
import re
import time
from pathlib import Path
from typing import Any

import httpx
import pandas as pd
import streamlit as st

from backend.ats_enhancer import (
    analyze_ats_score,
    build_ats_docx_bytes,
    build_ats_pdf_bytes,
    enhance_cv_for_ats,
    save_ats_files,
)
from backend.career_scraper import search_direct_career_jobs
from backend.config import (
    BACKEND_API_URL,
    DEFAULT_CV_PATH,
    INSTITUTION_CATEGORIES,
    OUTPUTS_DIR,
    get_smtp_config,
)
from backend.cv_parser import parse_cv_bytes, parse_cv_file
from backend.database import JobDatabase
from backend.email_finder import enrich_missing_job_emails
from backend.email_verifier import scan_gmail_bounces, verify_email_address
from backend.job_titles import generate_job_titles
from backend.llm_client import LLMClient
from backend.mailer import GmailMailer, get_smtp_setup_guide, save_smtp_to_local_env
from backend.proposal_generator import generate_job_proposal

st.set_page_config(
    page_title="Direct-Career Job Seeker | Hospitals, Labs & Universities",
    page_icon="🏥",
    layout="wide",
    initial_sidebar_state="expanded",
)

# Subtle custom styling
st.markdown(
    """
    <style>
    .block-container { padding-top: 1.5rem; padding-bottom: 2rem; }
    .metric-card {
        background: #f8fafc;
        border: 1px solid #e2e8f0;
        border-radius: 10px;
        padding: 0.9rem 1.1rem;
    }
    .badge-direct {
        display: inline-block;
        background: #dcfce7;
        color: #166534;
        padding: 0.2rem 0.65rem;
        border-radius: 999px;
        font-size: 0.82rem;
        font-weight: 600;
    }
    </style>
    """,
    unsafe_allow_html=True,
)


# ---------------------------------------------------------------------------
# Backend API Client (talks to FastAPI if running, falls back seamlessly)
# ---------------------------------------------------------------------------
class BackendClient:
    def __init__(self, base_url: str) -> None:
        self.base_url = base_url.rstrip("/")
        self._db = JobDatabase()

    def is_api_online(self) -> bool:
        try:
            r = httpx.get(f"{self.base_url}/health", timeout=0.8)
            return r.status_code == 200
        except Exception:
            return False

    def load_default_cv(self) -> dict[str, Any]:
        try:
            r = httpx.get(f"{self.base_url}/cv/default", timeout=10.0)
            if r.status_code == 200:
                return r.json()
        except Exception:
            pass
        cv = parse_cv_file(DEFAULT_CV_PATH)
        return {
            "cv": cv,
            "ats_audit": analyze_ats_score(cv),
            "job_titles": generate_job_titles(cv),
        }

    def parse_uploaded_cv(self, file_bytes: bytes, filename: str) -> dict[str, Any]:
        try:
            r = httpx.post(
                f"{self.base_url}/cv/parse",
                files={"file": (filename, file_bytes)},
                timeout=15.0,
            )
            if r.status_code == 200:
                return r.json()
        except Exception:
            pass
        cv = parse_cv_bytes(file_bytes, filename)
        return {
            "cv": cv,
            "ats_audit": analyze_ats_score(cv),
            "job_titles": generate_job_titles(cv),
        }

    def generate_titles(self, cv_data: dict[str, Any], llm_cfg: dict[str, str] | None) -> list[dict[str, Any]]:
        try:
            r = httpx.post(
                f"{self.base_url}/cv/job-titles",
                json={"cv_data": cv_data, "llm": llm_cfg},
                timeout=45.0,
            )
            if r.status_code == 200:
                return r.json().get("job_titles", [])
        except Exception:
            pass
        llm = LLMClient(**llm_cfg) if llm_cfg and llm_cfg.get("api_key") else None
        return generate_job_titles(cv_data, llm=llm)

    def enhance_ats(
        self,
        cv_data: dict[str, Any],
        target_role: str,
        target_requirements: str,
        llm_cfg: dict[str, str] | None,
    ) -> dict[str, Any]:
        try:
            r = httpx.post(
                f"{self.base_url}/cv/enhance-ats",
                json={
                    "cv_data": cv_data,
                    "target_role": target_role,
                    "target_job_requirements": target_requirements,
                    "llm": llm_cfg,
                },
                timeout=60.0,
            )
            if r.status_code == 200:
                data = r.json()
                data["pdf_bytes"] = base64.b64decode(data["pdf_base64"])
                data["docx_bytes"] = base64.b64decode(data["docx_base64"])
                return data
        except Exception:
            pass
        llm = LLMClient(**llm_cfg) if llm_cfg and llm_cfg.get("api_key") else None
        res = enhance_cv_for_ats(cv_data, target_role, target_requirements, llm=llm)
        pdf_bytes = build_ats_pdf_bytes(res["enhanced_cv"])
        docx_bytes = build_ats_docx_bytes(res["enhanced_cv"])
        save_ats_files(res["enhanced_cv"], base_name=f"{res['enhanced_cv'].get('full_name', 'Candidate')}_ATS_CV")
        res["pdf_bytes"] = pdf_bytes
        res["docx_bytes"] = docx_bytes
        return res

    def search_jobs(
        self,
        city: str,
        categories: list[str],
        target_titles: list[str],
        cv_keywords: list[str],
        use_osm: bool,
        use_web_search: bool,
        max_institutions: int,
    ) -> dict[str, Any]:
        payload = {
            "city": city,
            "categories": categories,
            "target_titles": target_titles,
            "cv_keywords": cv_keywords,
            "use_osm": use_osm,
            "use_web_search": use_web_search,
            "max_institutions": max_institutions,
        }
        try:
            r = httpx.post(f"{self.base_url}/jobs/search", json=payload, timeout=180.0)
            if r.status_code == 200:
                return r.json()
        except Exception:
            pass
        result = search_direct_career_jobs(**payload)
        result["stored_jobs"] = self._db.upsert_jobs(result["jobs"])
        return result

    def list_jobs(self, city: str | None = None, category: str | None = None) -> list[dict[str, Any]]:
        try:
            params: dict[str, str] = {}
            if city:
                params["city"] = city
            if category and category != "All":
                params["category"] = category
            r = httpx.get(f"{self.base_url}/jobs", params=params, timeout=10.0)
            if r.status_code == 200:
                return r.json().get("jobs", [])
        except Exception:
            pass
        return self._db.list_jobs(city=city, category=category)

    def update_job(self, job_id: int, **fields: Any) -> dict[str, Any] | None:
        try:
            r = httpx.patch(f"{self.base_url}/jobs/{job_id}", json=fields, timeout=10.0)
            if r.status_code == 200:
                return r.json().get("job")
        except Exception:
            pass
        return self._db.update_job_fields(job_id, **fields)

    def generate_proposal(
        self,
        cv_data: dict[str, Any],
        institution_name: str,
        job_title: str,
        category: str,
        job_requirements: str,
        tone: str,
        job_id: int | None,
        llm_cfg: dict[str, str] | None,
    ) -> dict[str, Any]:
        payload = {
            "cv_data": cv_data,
            "institution_name": institution_name,
            "job_title": job_title,
            "category": category,
            "job_requirements": job_requirements,
            "tone": tone,
            "job_id": job_id,
            "llm": llm_cfg,
        }
        try:
            r = httpx.post(f"{self.base_url}/proposals/generate", json=payload, timeout=60.0)
            if r.status_code == 200:
                return r.json()
        except Exception:
            pass
        llm = LLMClient(**llm_cfg) if llm_cfg and llm_cfg.get("api_key") else None
        prop = generate_job_proposal(
            cv_data=cv_data,
            institution_name=institution_name,
            job_title=job_title,
            category=category,
            job_requirements=job_requirements,
            tone=tone,
            llm=llm,
        )
        if job_id is not None:
            self._db.update_job_fields(
                job_id,
                proposal_subject=prop["subject"],
                proposal_body=prop["email_body"],
                cover_letter=prop["cover_letter"],
                status="Proposal Ready",
            )
        return prop

    def test_smtp(self, email: str, password: str, host: str, port: int) -> dict[str, Any]:
        payload = {
            "smtp_email": email,
            "smtp_password": password,
            "smtp_host": host,
            "smtp_port": port,
        }
        try:
            r = httpx.post(f"{self.base_url}/email/test", json=payload, timeout=25.0)
            if r.status_code == 200:
                return r.json()
        except Exception:
            pass
        return GmailMailer(email, password, host, port).test_connection()

    def save_smtp_env(self, email: str, password: str, host: str, port: int) -> dict[str, Any]:
        payload = {
            "smtp_email": email,
            "smtp_password": password,
            "smtp_host": host,
            "smtp_port": port,
        }
        try:
            r = httpx.post(f"{self.base_url}/email/save-env", json=payload, timeout=10.0)
            if r.status_code == 200:
                return r.json()
        except Exception:
            pass
        return save_smtp_to_local_env(email, password, host, port)

    def get_smtp_guide(self) -> dict[str, Any]:
        try:
            r = httpx.get(f"{self.base_url}/email/smtp-guide", timeout=5.0)
            if r.status_code == 200:
                return r.json()
        except Exception:
            pass
        return get_smtp_setup_guide()

    def send_email(
        self,
        smtp_email: str,
        smtp_password: str,
        smtp_host: str,
        smtp_port: int,
        recipient_email: str,
        subject: str,
        body: str,
        job_id: int | None = None,
        institution_name: str = "",
        reply_to: str | None = None,
        cc_self: bool = False,
        attachment_bytes: bytes | None = None,
        attachment_filename: str | None = None,
        allow_duplicate: bool = False,
        is_test: bool = False,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "smtp_email": smtp_email,
            "smtp_password": smtp_password,
            "smtp_host": smtp_host,
            "smtp_port": smtp_port,
            "recipient_email": recipient_email,
            "subject": subject,
            "body": body,
            "job_id": job_id,
            "institution_name": institution_name,
            "reply_to": reply_to,
            "cc_self": cc_self,
            "attachment_filename": attachment_filename,
            "attachment_base64": base64.b64encode(attachment_bytes).decode("ascii") if attachment_bytes else None,
            "allow_duplicate": allow_duplicate,
            "is_test": is_test,
        }
        try:
            r = httpx.post(f"{self.base_url}/email/send", json=payload, timeout=30.0)
            if r.status_code == 200:
                return r.json()
        except Exception:
            pass
        if not is_test:
            v = verify_email_address(recipient_email)
            if not v["deliverable"]:
                return {
                    "ok": False,
                    "invalid_email": True,
                    "verification": v,
                    "message": f"Blocked before sending — {v['reason']} {v['recommendation']}",
                }
        if not is_test and not allow_duplicate:
            existing = self._db.has_sent_to(recipient_email)
            if existing:
                if existing.get("delivery_status") == "Bounced":
                    return {
                        "ok": False,
                        "duplicate_blocked": True,
                        "bounced_blocked": True,
                        "already_sent": existing,
                        "message": (
                            f"Blocked — {existing['recipient_email']} previously BOUNCED "
                            f"({existing.get('bounce_reason') or 'Address rejected'}). "
                            "Use the institution's Official Career Portal or enter a different HR email."
                        ),
                    }
                return {
                    "ok": False,
                    "duplicate_blocked": True,
                    "already_sent": existing,
                    "message": (
                        f"Duplicate blocked: You already sent an application to {existing['recipient_email']} "
                        f"on {existing['last_sent_at']} (Subject: {existing['last_subject']}). "
                        "Enable 'Allow re-sending' if you intentionally want to send again."
                    ),
                }
        mailer = GmailMailer(smtp_email, smtp_password, smtp_host, smtp_port)
        res = mailer.send_application(
            recipient_email=recipient_email,
            subject=subject,
            body=body,
            attachment_bytes=attachment_bytes,
            attachment_filename=attachment_filename,
            reply_to=reply_to,
            cc_self=cc_self,
        )
        self._db.log_email(
            job_id=job_id,
            recipient_email=recipient_email,
            subject=subject,
            attachment_name=attachment_filename or "",
            status="Sent" if res["ok"] else "Failed",
            error_message="" if res["ok"] else res["message"],
            is_test=is_test,
            institution_name=institution_name,
        )
        return res

    def email_logs(self) -> list[dict[str, Any]]:
        try:
            r = httpx.get(f"{self.base_url}/email/logs", timeout=10.0)
            if r.status_code == 200:
                return r.json().get("logs", [])
        except Exception:
            pass
        return self._db.list_email_logs()

    def list_sent_recipients(self) -> list[dict[str, Any]]:
        try:
            r = httpx.get(f"{self.base_url}/email/sent-recipients", timeout=10.0)
            if r.status_code == 200:
                return r.json().get("sent_recipients", [])
        except Exception:
            pass
        return self._db.list_sent_recipients()

    def remove_sent_recipient(self, email: str) -> bool:
        try:
            r = httpx.delete(f"{self.base_url}/email/sent-recipients", params={"email": email}, timeout=10.0)
            if r.status_code == 200:
                return bool(r.json().get("ok"))
        except Exception:
            pass
        return self._db.remove_sent_recipient(email)

    def verify_email(self, recipient_email: str, website_url: str = "") -> dict[str, Any]:
        try:
            r = httpx.post(
                f"{self.base_url}/email/verify",
                json={"recipient_email": recipient_email, "website_url": website_url},
                timeout=10.0,
            )
            if r.status_code == 200:
                return r.json()
        except Exception:
            pass
        return verify_email_address(recipient_email, website_url=website_url)

    def mark_bounced(self, recipient_email: str, bounce_reason: str = "") -> dict[str, Any]:
        try:
            r = httpx.post(
                f"{self.base_url}/email/mark-bounced",
                json={"recipient_email": recipient_email, "bounce_reason": bounce_reason},
                timeout=10.0,
            )
            if r.status_code == 200:
                return r.json()
        except Exception:
            pass
        rec = self._db.mark_recipient_bounced(recipient_email, bounce_reason)
        return {"ok": rec is not None, "record": rec}

    def sync_bounces(self, smtp_email: str, smtp_password: str) -> dict[str, Any]:
        try:
            r = httpx.post(
                f"{self.base_url}/email/sync-bounces",
                json={"smtp_email": smtp_email, "smtp_password": smtp_password},
                timeout=30.0,
            )
            if r.status_code == 200:
                return r.json()
        except Exception:
            pass
        scan = scan_gmail_bounces(smtp_email=smtp_email, smtp_password=smtp_password)
        if not scan["ok"]:
            return scan
        marked = []
        for b in scan["bounces"]:
            rec = self._db.mark_recipient_bounced(b["recipient_email"], b["reason"])
            if rec:
                marked.append(rec)
        return {
            "ok": True,
            "bounces_found": len(scan["bounces"]),
            "unique_bounced_emails": len({b["recipient_email"].lower() for b in scan["bounces"]}),
            "bounces": scan["bounces"],
            "message": scan["message"],
        }

    def enrich_emails(self, city: str | None = None, max_institutions: int = 35) -> dict[str, Any]:
        payload = {"city": city, "max_institutions": max_institutions, "use_web_fallback": True}
        try:
            r = httpx.post(f"{self.base_url}/jobs/enrich-emails", json=payload, timeout=75.0)
            if r.status_code == 200:
                return r.json()
        except Exception:
            pass
        return enrich_missing_job_emails(db=self._db, city=city, max_institutions=max_institutions, use_web_fallback=True)


# ---------------------------------------------------------------------------
# Session State Initialization
# ---------------------------------------------------------------------------
if "backend_url" not in st.session_state:
    st.session_state.backend_url = BACKEND_API_URL

api = BackendClient(st.session_state.backend_url)

if "cv_data" not in st.session_state or (
    st.session_state.get("cv_filename") == "Dr_Naglaa_Moustafa_Senior_Registrar_CV_ATS1.pdf"
    and DEFAULT_CV_PATH.exists()
    and DEFAULT_CV_PATH.name != "Dr_Naglaa_Moustafa_Senior_Registrar_CV_ATS1.pdf"
):
    if DEFAULT_CV_PATH.exists():
        loaded = api.load_default_cv()
        st.session_state.cv_data = loaded["cv"]
        st.session_state.cv_bytes = DEFAULT_CV_PATH.read_bytes()
        st.session_state.cv_filename = DEFAULT_CV_PATH.name
        st.session_state.ats_audit = loaded["ats_audit"]
        st.session_state.job_titles = loaded["job_titles"]
        st.session_state.selected_titles = [t["title"] for t in loaded["job_titles"]]
        st.session_state["active_target_titles"] = list(st.session_state.selected_titles)
        st.session_state.ats_result = None
    else:
        st.session_state.cv_data = None
        st.session_state.cv_bytes = None
        st.session_state.cv_filename = ""
        st.session_state.ats_audit = None
        st.session_state.job_titles = []

if "ats_result" not in st.session_state:
    st.session_state.ats_result = None

if "selected_titles" not in st.session_state and st.session_state.job_titles:
    st.session_state.selected_titles = [t["title"] for t in st.session_state.job_titles]

if "last_search_stats" not in st.session_state:
    st.session_state.last_search_stats = None

# Initialize Gmail SMTP credentials dynamically from local .env (synced between Sidebar & Tab 6)
_init_smtp = get_smtp_config()
for _field, _default_val in (
    ("smtp_email", _init_smtp["smtp_email"]),
    ("smtp_password", _init_smtp["smtp_password"]),
    ("smtp_host", _init_smtp["smtp_host"]),
    ("smtp_port", int(_init_smtp["smtp_port"])),
    ("cc_self", True),
):
    if _field not in st.session_state or (
        _field in ("smtp_email", "smtp_password")
        and not st.session_state[_field]
        and _default_val
    ):
        st.session_state[_field] = _default_val
    if f"sb_{_field}" not in st.session_state or (
        _field in ("smtp_email", "smtp_password")
        and not st.session_state[f"sb_{_field}"]
        and st.session_state[_field]
    ):
        st.session_state[f"sb_{_field}"] = st.session_state[_field]
    if f"t6_{_field}" not in st.session_state or (
        _field in ("smtp_email", "smtp_password")
        and not st.session_state[f"t6_{_field}"]
        and st.session_state[_field]
    ):
        st.session_state[f"t6_{_field}"] = st.session_state[_field]


def _sync_smtp_from(source_prefix: str, field: str) -> None:
    val = st.session_state[f"{source_prefix}_{field}"]
    st.session_state[field] = val
    other_prefix = "t6" if source_prefix == "sb" else "sb"
    st.session_state[f"{other_prefix}_{field}"] = val


def _get_available_ats_attachments(cv_obj: dict[str, Any]) -> tuple[bytes | None, str, bytes | None, str]:
    """Return (pdf_bytes, pdf_name, docx_bytes, docx_name) from session or saved outputs/."""
    safe_base = re.sub(r"[^A-Za-z0-9_\-]+", "_", f"{cv_obj.get('full_name', 'Candidate')}_ATS_CV").strip("_") or "ATS_CV"
    if st.session_state.ats_result is not None:
        return (
            st.session_state.ats_result["pdf_bytes"],
            f"{safe_base}.pdf",
            st.session_state.ats_result["docx_bytes"],
            f"{safe_base}.docx",
        )
    saved_pdf: Path = OUTPUTS_DIR / f"{safe_base}.pdf"
    saved_docx: Path = OUTPUTS_DIR / f"{safe_base}.docx"
    pdf_b = saved_pdf.read_bytes() if saved_pdf.exists() else None
    docx_b = saved_docx.read_bytes() if saved_docx.exists() else None
    return pdf_b, f"{safe_base}.pdf", docx_b, f"{safe_base}.docx"


# ---------------------------------------------------------------------------
# Sidebar Configuration
# ---------------------------------------------------------------------------
with st.sidebar:
    st.title("⚙️ Configuration")

    api_online = api.is_api_online()
    if api_online:
        st.success(f"Backend API Online ({st.session_state.backend_url})")
    else:
        st.info("Running in Embedded Local Backend Mode (start FastAPI with `./run.sh` for external REST API).")

    st.divider()
    st.subheader("📄 Candidate CV")
    uploaded = st.file_uploader("Upload CV (PDF or DOCX)", type=["pdf", "docx"])
    if uploaded is not None:
        raw_bytes = uploaded.getvalue()
        if uploaded.name != st.session_state.cv_filename or raw_bytes != st.session_state.cv_bytes:
            with st.spinner("Parsing CV & generating job titles..."):
                parsed = api.parse_uploaded_cv(raw_bytes, uploaded.name)
                st.session_state.cv_data = parsed["cv"]
                st.session_state.cv_bytes = raw_bytes
                st.session_state.cv_filename = uploaded.name
                st.session_state.ats_audit = parsed["ats_audit"]
                st.session_state.job_titles = parsed["job_titles"]
                st.session_state.selected_titles = [t["title"] for t in parsed["job_titles"]]
                st.session_state["active_target_titles"] = list(st.session_state.selected_titles)
                st.session_state.ats_result = None
            st.success(f"Loaded: {uploaded.name}")
    elif st.session_state.cv_filename:
        st.caption(f"Active CV: **{st.session_state.cv_filename}**")

    st.divider()
    st.subheader("📧 Gmail SMTP Setup")
    st.text_input(
        "Gmail Address",
        key="sb_smtp_email",
        placeholder="your.email@gmail.com",
        on_change=_sync_smtp_from,
        args=("sb", "smtp_email"),
    )
    st.text_input(
        "Gmail App Password (16 chars)",
        key="sb_smtp_password",
        type="password",
        help="Enable 2-Step Verification on Google Account, then create an App Password at myaccount.google.com/apppasswords.",
        on_change=_sync_smtp_from,
        args=("sb", "smtp_password"),
    )
    col_h, col_p = st.columns([2, 1])
    with col_h:
        st.text_input(
            "SMTP Host",
            key="sb_smtp_host",
            on_change=_sync_smtp_from,
            args=("sb", "smtp_host"),
        )
    with col_p:
        st.number_input(
            "Port",
            key="sb_smtp_port",
            step=1,
            min_value=1,
            max_value=65535,
            on_change=_sync_smtp_from,
            args=("sb", "smtp_port"),
        )
    st.checkbox(
        "CC myself on sent applications",
        key="sb_cc_self",
        on_change=_sync_smtp_from,
        args=("sb", "cc_self"),
    )

    smtp_email = st.session_state.smtp_email
    smtp_password = st.session_state.smtp_password
    smtp_host = st.session_state.smtp_host
    smtp_port = int(st.session_state.smtp_port)
    cc_self = bool(st.session_state.cc_self)

    sb_b1, sb_b2 = st.columns(2)
    with sb_b1:
        if st.button("🔌 Test SMTP", width="stretch"):
            with st.spinner("Testing SMTP login..."):
                res = api.test_smtp(smtp_email, smtp_password, smtp_host, smtp_port)
            if res["ok"]:
                st.success(res["message"])
            else:
                st.error(res["message"])
    with sb_b2:
        if st.button("💾 Save .env", width="stretch"):
            if not smtp_email or not smtp_password:
                st.error("Enter Gmail & App Password first.")
            else:
                saved = api.save_smtp_env(smtp_email, smtp_password, smtp_host, smtp_port)
                st.success("Saved to .env!")

    st.caption("You can also enter & test Gmail in **Tab 6: Gmail SMTP Setup & Test**.")

    st.divider()
    with st.expander("🤖 Optional AI / LLM Boost", expanded=False):
        st.caption(
            "Works 100% out of the box with our built-in Clinical Pathology expert engine. "
            "Optionally connect Gemini / OpenAI / OpenRouter / Groq for AI rewriting."
        )
        llm_provider = st.selectbox("Provider", ["", "gemini", "openai", "openrouter", "groq"])
        llm_api_key = st.text_input("API Key", type="password")
        llm_model = st.text_input("Model (optional)", placeholder="e.g., gemini-2.0-flash or gpt-4o-mini")

    llm_cfg = (
        {"provider": llm_provider, "api_key": llm_api_key, "model": llm_model}
        if llm_provider and llm_api_key
        else None
    )


# ---------------------------------------------------------------------------
# Header
# ---------------------------------------------------------------------------
st.title("🏥 Direct-Career Medical & Academic Job Seeker")
_smtp_ready_badge = (
    f'<span class="badge-direct" style="margin-left:8px;background:#dbeafe;color:#1e40af;">'
    f'Gmail SMTP Ready: {smtp_email}</span>'
    if (smtp_email and len((smtp_password or "").replace(" ", "")) >= 16)
    else '<span class="badge-direct" style="margin-left:8px;background:#fef3c7;color:#92400e;">'
    'Gmail SMTP Not Configured — Open Sidebar or Tab 6</span>'
)
st.markdown(
    '<span class="badge-direct">Direct Official Websites Only — Recruitment Platforms Strictly Excluded</span>'
    + _smtp_ready_badge,
    unsafe_allow_html=True,
)

cv = st.session_state.cv_data
if not cv:
    st.warning("Please upload a PDF or DOCX CV in the sidebar to get started.")
    st.stop()


# ---------------------------------------------------------------------------
# Main Tabs
# ---------------------------------------------------------------------------
tab_cv, tab_search, tab_jobs, tab_ats, tab_proposal, tab_smtp = st.tabs(
    [
        "1️⃣ CV & Job Titles",
        "2️⃣ City Direct Career Search",
        "3️⃣ Found Jobs Table & Send",
        "4️⃣ ATS CV Enhancer",
        "5️⃣ Custom Proposal Generator",
        "6️⃣ Gmail SMTP Setup & Test",
    ]
)

# ===========================================================================
# TAB 1: CV PROFILE & ALL POSSIBLE JOB TITLES
# ===========================================================================
with tab_cv:
    st.subheader(f"Candidate Profile: {cv.get('full_name', '')}")
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Current Headline", (cv.get("headline") or "N/A")[:28])
    c2.metric("Experience", f"{cv.get('years_experience', 0)}+ Years")
    c3.metric("Generated Job Titles", len(st.session_state.job_titles))
    c4.metric(
        "Current ATS Score",
        f"{st.session_state.ats_audit['score']}/100" if st.session_state.ats_audit else "N/A",
    )

    with st.expander("📋 Parsed CV Details", expanded=True):
        info_left, info_right = st.columns([1.2, 1])
        with info_left:
            st.markdown(f"**Location:** {cv.get('location') or 'N/A'}")
            st.markdown(f"**Phone:** {cv.get('phone') or 'N/A'}")
            st.markdown(f"**Email:** {cv.get('email') or 'N/A'}")
            if cv.get("license_info"):
                st.markdown(f"**Licensure:** `{cv['license_info']}`")
            st.markdown("**Professional Profile:**")
            st.write(cv.get("summary", ""))
        with info_right:
            st.markdown("**Education & Academic Qualifications:**")
            for edu in cv.get("education", []):
                st.markdown(f"- {edu}")
            st.markdown("**Registrations & Licenses:**")
            for reg in cv.get("registrations", []):
                st.markdown(f"- {reg}")

        st.markdown("**Core Competencies:**")
        st.write(" • ".join(cv.get("core_competencies", [])))

        if cv.get("experience"):
            st.markdown("**Professional Experience:**")
            for exp in cv["experience"]:
                st.markdown(f"**{exp['title']}** | *{exp['dates']}* — {exp.get('organization', '')}")
                for b in exp.get("bullets", [])[:4]:
                    st.markdown(f"  - {b}")

    st.divider()
    col_t_hdr, col_t_btn = st.columns([3, 1])
    with col_t_hdr:
        st.subheader("🎯 All Possible Job Titles for This CV")
        st.caption(
            "Automatically derived across Hospitals, Medical Labs, Pathology Labs, and Universities. "
            "Select which titles to prioritize when scanning institutional career pages."
        )
    with col_t_btn:
        if st.button("🔄 Regenerate Job Titles", width="stretch"):
            with st.spinner("Generating all eligible job titles..."):
                st.session_state.job_titles = api.generate_titles(cv, llm_cfg)
                st.session_state.selected_titles = [t["title"] for t in st.session_state.job_titles]
                st.session_state["active_target_titles"] = list(st.session_state.selected_titles)
            st.success(f"Generated {len(st.session_state.job_titles)} job titles!")

    titles_df = pd.DataFrame(st.session_state.job_titles)
    if not titles_df.empty:
        sector_filter = st.multiselect(
            "Filter Titles by Sector",
            options=sorted(titles_df["sector"].unique().tolist()),
            default=sorted(titles_df["sector"].unique().tolist()),
        )
        filtered_titles = titles_df[titles_df["sector"].isin(sector_filter)]
        st.dataframe(
            filtered_titles[["sector", "title", "seniority", "match_reason"]],
            width="stretch",
            hide_index=True,
        )

        all_title_names = [t["title"] for t in st.session_state.job_titles]
        if "active_target_titles" not in st.session_state:
            st.session_state["active_target_titles"] = [
                t for t in st.session_state.selected_titles if t in all_title_names
            ] or list(all_title_names)
        else:
            st.session_state["active_target_titles"] = [
                t for t in st.session_state["active_target_titles"] if t in all_title_names
            ]

        st.session_state.selected_titles = st.multiselect(
            "Active Target Job Titles Used for Career Page Matching",
            options=all_title_names,
            key="active_target_titles",
        )

        custom_title = st.text_input("Add an extra custom job title (optional)", placeholder="e.g., Chief of Pathology")
        if st.button("➕ Add Custom Title") and custom_title.strip():
            ct = custom_title.strip()
            if ct not in all_title_names:
                st.session_state.job_titles.append(
                    {
                        "title": ct,
                        "sector": "Hospital",
                        "seniority": "Custom",
                        "match_reason": "User-added target title",
                        "search_keywords": [w.lower() for w in ct.split() if len(w) > 3],
                    }
                )
            if ct not in st.session_state["active_target_titles"]:
                st.session_state["active_target_titles"].append(ct)
            st.session_state.selected_titles = list(st.session_state["active_target_titles"])
            st.rerun()


# ===========================================================================
# TAB 2: DIRECT INSTITUTIONAL CAREER SEARCH BY CITY
# ===========================================================================
with tab_search:
    st.subheader("🔎 Discover Hospitals, Medical Labs, Pathology Labs & Universities")
    st.markdown(
        "This backend crawler discovers institutions in your chosen city using **verified regional directories**, "
        "**OpenStreetMap Overpass API**, and **live official-website search**, then crawls **ONLY each institution's "
        "official career section** (strictly blocking LinkedIn, Indeed, Bayt, Glassdoor, GulfTalent, Naukri, etc.)."
    )

    default_city = "Riyadh, Saudi Arabia"
    if cv.get("location"):
        default_city = cv["location"]

    s_col1, s_col2 = st.columns([1.4, 1.6])
    with s_col1:
        target_city = st.text_input("Target City", value=default_city, placeholder="e.g., Riyadh, Jeddah, Dammam, Dubai, Cairo")
        max_inst = st.slider("Max Institutions to Crawl", min_value=5, max_value=45, value=25, step=5)
    with s_col2:
        selected_categories = st.multiselect(
            "Institution Types to Search",
            options=INSTITUTION_CATEGORIES,
            default=INSTITUTION_CATEGORIES,
        )
        c_opt1, c_opt2 = st.columns(2)
        with c_opt1:
            use_osm = st.checkbox("Use Live OpenStreetMap Discovery", value=True)
        with c_opt2:
            use_web_search = st.checkbox("Use Live Official-Website Search", value=True)

    if st.button("🚀 Search Direct Career Websites Now", type="primary", width="stretch"):
        if not target_city.strip() or not selected_categories:
            st.error("Please enter a city and select at least one institution category.")
        else:
            with st.spinner(
                f"Discovering {', '.join(selected_categories)} in {target_city} and crawling official career pages... "
                "(this typically takes 15–40 seconds)"
            ):
                search_res = api.search_jobs(
                    city=target_city.strip(),
                    categories=selected_categories,
                    target_titles=st.session_state.selected_titles or [t["title"] for t in st.session_state.job_titles],
                    cv_keywords=cv.get("core_competencies", [])[:15],
                    use_osm=use_osm,
                    use_web_search=use_web_search,
                    max_institutions=max_inst,
                )
                st.session_state.last_search_stats = search_res
            st.success(
                f"Done! Scanned **{search_res['institutions_scanned']}** official institutional websites in **{search_res['city']}** "
                f"and found **{search_res['jobs_found']}** direct career listings / portals. Go to Tab 3 to review & send!"
            )

    if st.session_state.last_search_stats:
        stats = st.session_state.last_search_stats
        m1, m2, m3, m4 = st.columns(4)
        m1.metric("Institutions Scanned", stats.get("institutions_scanned", 0))
        m2.metric("Career Listings / Portals", stats.get("jobs_found", 0))
        m3.metric("Live OSM Discovered", stats.get("osm_discovered", 0))
        m4.metric("Live Web Discovered", stats.get("web_discovered", 0))

        preview_jobs = stats.get("jobs", [])
        if preview_jobs:
            prev_df = pd.DataFrame(preview_jobs)[
                ["institution_name", "category", "job_title", "hr_email", "match_score", "career_page_url", "source"]
            ]
            st.dataframe(
                prev_df,
                width="stretch",
                hide_index=True,
                column_config={
                    "career_page_url": st.column_config.LinkColumn("Direct Career Page"),
                    "match_score": st.column_config.ProgressColumn("Match %", min_value=0, max_value=100),
                },
            )


# ===========================================================================
# TAB 3: FOUND JOBS TABLE + SEND CV & PROPOSAL
# ===========================================================================
with tab_jobs:
    hdr_c1, hdr_c2 = st.columns([2.2, 1.0])
    with hdr_c1:
        st.subheader("📊 Organized Job Queue & One-by-One Sender")
    with hdr_c2:
        if st.button("🔎 Find Missing HR Emails", type="secondary", width="stretch", help="Deeply crawl official contact/HR/career pages & domain search to fill missing HR emails."):
            with st.spinner("Deep-scanning official websites for missing HR & recruitment emails (up to 45s)..."):
                enr = api.enrich_emails()
            st.session_state["tab3_send_flash"] = enr.get("message", "Email enrichment finished.")
            st.rerun()

    all_stored_jobs = api.list_jobs()
    saved_sent_list = api.list_sent_recipients()
    sent_email_map: dict[str, dict[str, Any]] = {
        r["recipient_email_lower"]: r for r in saved_sent_list
    }

    if not all_stored_jobs:
        st.info("No jobs discovered yet. Go to **Tab 2: City Direct Career Search** and run a search first.")
    else:
        # Enrich status flags on all jobs
        for j in all_stored_jobs:
            norm_hr = (j.get("hr_email") or "").strip().lower()
            sr_info = sent_email_map.get(norm_hr) if norm_hr else None
            is_bounced = bool(
                j.get("status") == "Bounced"
                or j.get("email_bounced")
                or (sr_info and sr_info.get("delivery_status") == "Bounced")
            )
            is_already_sent = bool(j.get("status") == "Sent" or j.get("email_already_sent") or sr_info)
            j["already_sent_flag"] = is_already_sent
            j["bounced_flag"] = is_bounced
            j["has_hr_email"] = bool(norm_hr)
            j["queue_tier"] = (
                0 if (norm_hr and not is_already_sent and not is_bounced)
                else 1 if (not norm_hr and not is_already_sent and not is_bounced)
                else 2 if (is_already_sent and not is_bounced)
                else 3
            )
            j["sent_badge"] = (
                "❌ Bounced" if is_bounced
                else ("✅ Sent" if is_already_sent
                      else ("📧 Ready" if norm_hr else "🌐 Portal Only"))
            )

        # Summary metrics across unique institutions
        _ready_unique_emails = {
            (j.get("hr_email") or "").strip().lower()
            for j in all_stored_jobs
            if j["queue_tier"] == 0
        }
        _portal_only_insts = {
            j["institution_name"]
            for j in all_stored_jobs
            if j["queue_tier"] == 1
        }
        _sent_ok_count = sum(1 for r in saved_sent_list if r.get("delivery_status") != "Bounced")
        _bounced_count = sum(1 for r in saved_sent_list if r.get("delivery_status") == "Bounced")

        qm1, qm2, qm3, qm4 = st.columns(4)
        qm1.metric("📧 Ready to Email (Unique)", len(_ready_unique_emails))
        qm2.metric("🌐 Portal Only (No Email)", len(_portal_only_insts))
        qm3.metric("✅ Emails Sent", _sent_ok_count)
        qm4.metric("❌ Bounced", _bounced_count)

        _top_flash = st.session_state.pop("tab3_send_flash", None)
        if _top_flash:
            st.success(_top_flash)

        # Clean filter & organization bar
        f1, f2, f3, f4 = st.columns([1.1, 1.1, 1.1, 1.3])
        cities = sorted({j["city"] for j in all_stored_jobs if j.get("city")})
        with f1:
            city_filter = st.selectbox("City", ["All"] + cities)
        with f2:
            cat_filter = st.selectbox("Category", ["All"] + INSTITUTION_CATEGORIES)
        with f3:
            queue_view = st.selectbox(
                "Organize View",
                [
                    "Ready to Email First (All Unsent)",
                    "Only Ready to Email (Has HR Email)",
                    "Only Portal / Missing Email",
                    "Show Everything (Including Sent)",
                ],
                index=0,
            )
        with f4:
            search_kw = st.text_input("Search institution / title / email", placeholder="e.g., KFSH, Al Borg, University")

        o_col1, o_col2, o_col3 = st.columns([1.2, 1.2, 1.2])
        with o_col1:
            dedup_by_inst = st.checkbox(
                "One Row per Institution / Email (Recommended)",
                value=True,
                help="Collapses duplicate listings sharing the same institution or HR email so you go cleanly one by one.",
            )
        with o_col2:
            auto_gen_proposal = st.checkbox(
                "Auto-Generate Proposal for Each Next Job",
                value=True,
                help="Automatically generates a tailored proposal whenever you advance to the next institution.",
            )
        with o_col3:
            auto_advance_on_send = st.checkbox(
                "Auto-Advance to Next Email After Sending",
                value=True,
                help="Immediately moves to the next unsent institution after sending instead of staying on the sent one.",
            )

        # Apply filters & smart priority sorting
        filtered_jobs: list[dict[str, Any]] = []
        for j in all_stored_jobs:
            if city_filter != "All" and j["city"] != city_filter:
                continue
            if cat_filter != "All" and j["category"] != cat_filter:
                continue
            if queue_view == "Ready to Email First (All Unsent)" and (j["already_sent_flag"] or j["bounced_flag"]):
                continue
            elif queue_view == "Only Ready to Email (Has HR Email)" and j["queue_tier"] != 0:
                continue
            elif queue_view == "Only Portal / Missing Email" and j["queue_tier"] != 1:
                continue
            if search_kw.strip():
                q = search_kw.strip().lower()
                if (
                    q not in j["institution_name"].lower()
                    and q not in j["job_title"].lower()
                    and q not in (j.get("hr_email") or "").lower()
                ):
                    continue
            filtered_jobs.append(j)

        # Sort cleanly: Ready to Email -> Portal Only -> Sent -> Bounced, then highest match score, then ID
        filtered_jobs.sort(key=lambda x: (x["queue_tier"], -float(x.get("match_score") or 0.0), x["id"]))

        # Deduplicate repeated rows for the same HR email or same institution so queue is crisp 1-by-1
        if dedup_by_inst:
            deduped: list[dict[str, Any]] = []
            seen_keys: set[str] = set()
            for j in filtered_jobs:
                norm_em = (j.get("hr_email") or "").strip().lower()
                key = f"em:{norm_em}" if norm_em else f"inst:{j['institution_name'].strip().lower()}"
                if key in seen_keys:
                    continue
                seen_keys.add(key)
                deduped.append(j)
            filtered_jobs = deduped

        st.caption(
            f"Organized queue: **{len(filtered_jobs)}** institution(s) shown "
            f"(from {len(all_stored_jobs)} total entries) | 🛡️ **{len(saved_sent_list)}** sent/bounced email(s) protected."
        )

        if not filtered_jobs:
            st.info(
                "No institutions match this view! Switch **Organize View** to **Show Everything (Including Sent)**, "
                "click **🔎 Find Missing HR Emails**, or run a new city search in **Tab 2**."
            )
        else:
            jobs_df = pd.DataFrame(filtered_jobs)
            st.dataframe(
                jobs_df[
                    [
                        "id",
                        "sent_badge",
                        "institution_name",
                        "category",
                        "hr_email",
                        "job_title",
                        "match_score",
                        "career_page_url",
                        "status",
                    ]
                ],
                width="stretch",
                hide_index=True,
                column_config={
                    "id": st.column_config.NumberColumn("ID", width="small"),
                    "sent_badge": "Queue Status",
                    "institution_name": "Institution",
                    "category": "Type",
                    "hr_email": "Direct HR Email",
                    "job_title": "Job / Portal Title",
                    "match_score": st.column_config.ProgressColumn("Match %", min_value=0, max_value=100),
                    "career_page_url": st.column_config.LinkColumn("Official Career Page"),
                    "status": "Status",
                },
            )

            st.divider()
            st.subheader("🚀 One-by-One Application Queue")

            queue_ids = [j["id"] for j in filtered_jobs]
            job_labels = {
                j["id"]: (
                    f"{idx + 1}/{len(filtered_jobs)} | {j['sent_badge']} | #{j['id']} [{j['category']}] "
                    f"{j['institution_name']} — {j.get('hr_email') or 'Portal Only'}"
                )
                for idx, j in enumerate(filtered_jobs)
            }

            # Maintain stable selection across reruns — NEVER jump back to #40!
            pending_next_id = st.session_state.pop("tab3_next_job_id", None)
            if pending_next_id in queue_ids:
                st.session_state["tab3_selected_job_id"] = pending_next_id
            elif st.session_state.get("tab3_selected_job_id") not in queue_ids:
                st.session_state["tab3_selected_job_id"] = queue_ids[0]

            cur_idx = queue_ids.index(st.session_state["tab3_selected_job_id"])

            # Queue navigation controls
            nav_prev, nav_sel, nav_next = st.columns([0.8, 2.8, 0.9])
            with nav_prev:
                st.markdown("<br>", unsafe_allow_html=True)
                if st.button("⬅️ Previous", width="stretch", disabled=(cur_idx <= 0), key="queue_prev_btn"):
                    st.session_state["tab3_next_job_id"] = queue_ids[cur_idx - 1]
                    st.rerun()
            with nav_sel:
                selected_job_id = st.selectbox(
                    f"Active Queue Item ({cur_idx + 1} of {len(queue_ids)})",
                    options=queue_ids,
                    format_func=lambda jid: job_labels[jid],
                    key="tab3_selected_job_id",
                )
            with nav_next:
                st.markdown("<br>", unsafe_allow_html=True)
                if st.button("⏭️ Skip / Next", width="stretch", disabled=(cur_idx >= len(queue_ids) - 1), key="queue_next_btn"):
                    st.session_state["tab3_next_job_id"] = queue_ids[cur_idx + 1]
                    st.rerun()

            cur_idx = queue_ids.index(selected_job_id)
            st.progress((cur_idx + 1) / max(1, len(queue_ids)), text=f"Queue Progress: Item {cur_idx + 1} of {len(queue_ids)}")
            sel_job = next(j for j in filtered_jobs if j["id"] == selected_job_id)

            j_left, j_right = st.columns([1, 1.3])
            with j_left:
                st.markdown(f"**Institution:** {sel_job['institution_name']}")
                st.markdown(f"**Category:** {sel_job['category']} | **City:** {sel_job['city']}")
                st.markdown(f"**Official Website:** [{sel_job['website_url']}]({sel_job['website_url']})")
                st.markdown(f"**Direct Career Page:** [{sel_job['career_page_url']}]({sel_job['career_page_url']})")
                if sel_job.get("matched_titles"):
                    st.markdown("**Matched Job Titles:** " + ", ".join(sel_job["matched_titles"]))

                if sel_job.get("all_emails"):
                    st.caption("Emails discovered on official website: " + ", ".join(sel_job["all_emails"]))

                recipient_email = st.text_input(
                    "Recipient HR / Recruitment Email",
                    value=sel_job.get("hr_email", ""),
                    key=f"rec_email_{selected_job_id}",
                    placeholder="careers@hospital.com",
                )
                v_col1, v_col2 = st.columns(2)
                with v_col1:
                    if st.button("🔍 Verify Email (MX Check)", key=f"verify_em_{selected_job_id}", width="stretch"):
                        with st.spinner("Checking DNS MX & role quality..."):
                            st.session_state[f"verify_res_{selected_job_id}"] = api.verify_email(
                                recipient_email, website_url=sel_job.get("website_url", "")
                            )
                with v_col2:
                    if sel_job.get("career_page_url"):
                        st.link_button(
                            "🌐 Apply on Official Portal",
                            url=sel_job["career_page_url"],
                            width="stretch",
                        )

                v_res = st.session_state.get(f"verify_res_{selected_job_id}")
                if v_res and v_res.get("email", "").lower() == (recipient_email or "").strip().lower():
                    if not v_res["deliverable"]:
                        st.error(f"❌ **Will Bounce:** {v_res['reason']} {v_res['recommendation']}")
                    elif v_res["risk"] == "medium":
                        st.warning(f"⚠️ **Caution:** {v_res['reason']} {v_res['recommendation']}")
                    else:
                        st.success(f"✅ **MX Verified:** {v_res['reason']}")

                edited_requirements = st.text_area(
                    "Job Requirements (scraped — you may also paste exact requirements from the career portal)",
                    value=sel_job.get("requirements", ""),
                    height=150,
                    key=f"req_txt_{selected_job_id}",
                )
                tone_choice = st.selectbox(
                    "Proposal Tone",
                    ["Formal Medical Executive", "Academic Faculty", "Concise Direct Pitch"],
                    key=f"tone_{selected_job_id}",
                )

                subj_key = f"subj_in_{selected_job_id}"
                body_key = f"body_in_{selected_job_id}"
                cl_key = f"cl_in_{selected_job_id}"

                b_col1, b_col2 = st.columns(2)
                with b_col1:
                    if st.button("💾 Save Email / Req Changes", key=f"save_btn_{selected_job_id}", width="stretch"):
                        api.update_job(selected_job_id, hr_email=recipient_email, requirements=edited_requirements)
                        st.toast("Saved HR email & requirements!", icon="💾")
                        st.rerun()
                with b_col2:
                    if st.button("✨ Generate Tailored Proposal", key=f"gen_prop_btn_{selected_job_id}", type="primary", width="stretch"):
                        with st.spinner("Generating proposal matched to job requirements..."):
                            api.update_job(selected_job_id, hr_email=recipient_email, requirements=edited_requirements)
                            prop = api.generate_proposal(
                                cv_data=cv,
                                institution_name=sel_job["institution_name"],
                                job_title=sel_job["job_title"],
                                category=sel_job["category"],
                                job_requirements=edited_requirements,
                                tone=tone_choice,
                                job_id=selected_job_id,
                                llm_cfg=llm_cfg,
                            )
                            # Update widget keys directly BEFORE they are rendered in j_right
                            st.session_state[subj_key] = prop["subject"]
                            st.session_state[body_key] = prop["email_body"]
                            st.session_state[cl_key] = prop["cover_letter"]
                            st.session_state[f"prop_notice_{selected_job_id}"] = True
                        st.toast("Tailored proposal generated!", icon="✨")
                        st.rerun()

            with j_right:
                # Auto-generate tailored proposal when entering a new queue item if enabled & body is empty
                needs_auto_gen = (
                    auto_gen_proposal
                    and not (st.session_state.get(body_key) or "").strip()
                    and not (sel_job.get("proposal_body") or "").strip()
                )
                if needs_auto_gen:
                    _auto_prop = api.generate_proposal(
                        cv_data=cv,
                        institution_name=sel_job["institution_name"],
                        job_title=sel_job["job_title"],
                        category=sel_job["category"],
                        job_requirements=edited_requirements,
                        tone=tone_choice,
                        job_id=selected_job_id,
                        llm_cfg=llm_cfg,
                    )
                    st.session_state[subj_key] = _auto_prop["subject"]
                    st.session_state[body_key] = _auto_prop["email_body"]
                    st.session_state[cl_key] = _auto_prop["cover_letter"]
                else:
                    if subj_key not in st.session_state:
                        st.session_state[subj_key] = (
                            sel_job.get("proposal_subject")
                            or f"Application for {sel_job['job_title']} – {cv.get('full_name', '')}"
                        )
                    if body_key not in st.session_state:
                        st.session_state[body_key] = sel_job.get("proposal_body") or ""
                    if cl_key not in st.session_state:
                        st.session_state[cl_key] = sel_job.get("cover_letter") or ""

                if st.session_state.pop(f"prop_notice_{selected_job_id}", False):
                    st.success("Tailored proposal generated and filled below! Review/edit, then send via Gmail SMTP.")

                email_subject = st.text_input("Email Subject", key=subj_key)
                email_body = st.text_area(
                    "Email Proposal Body (editable before sending)",
                    height=260,
                    key=body_key,
                    placeholder="Click 'Generate Tailored Proposal' on the left or write your proposal here...",
                )
                if st.session_state.get(cl_key):
                    with st.expander("📄 View / Download Formal Cover Letter", expanded=False):
                        st.text_area("Formal Cover Letter", height=220, key=cl_key)
                        st.download_button(
                            "⬇️ Download Cover Letter (.txt)",
                            data=st.session_state[cl_key].encode("utf-8"),
                            file_name=f"Cover_Letter_{sel_job['institution_name'][:35].replace(' ', '_')}.txt",
                            mime="text/plain",
                            key=f"dl_cl_{selected_job_id}",
                        )

                # Choose which CV attachment to send (auto-detects saved ATS files in outputs/ too)
                ats_pdf_b, ats_pdf_name, ats_docx_b, ats_docx_name = _get_available_ats_attachments(cv)
                att_options = [f"Original CV ({st.session_state.cv_filename})"]
                if ats_pdf_b is not None:
                    att_options.insert(0, "ATS-Enhanced CV (2-Page PDF) [Recommended]")
                if ats_docx_b is not None:
                    att_options.append("ATS-Enhanced CV (DOCX)")
                att_choice = st.radio("CV Attachment to Send", att_options, horizontal=True)

                # Duplicate & Bounce protection check for the current recipient email
                rec_norm = (recipient_email or "").strip().lower()
                prev_sent_rec = sent_email_map.get(rec_norm) if rec_norm else None
                allow_resend_single = False
                if prev_sent_rec:
                    if prev_sent_rec.get("delivery_status") == "Bounced":
                        st.error(
                            f"❌ **Previously Bounced:** `{prev_sent_rec['recipient_email']}` rejected delivery "
                            f"(*{prev_sent_rec.get('bounce_reason') or 'Address not found / rejected'}*). "
                            "**Recommended:** Click **🌐 Apply on Official Portal** on the left or enter a verified alternate HR email."
                        )
                    else:
                        st.warning(
                            f"🛡️ **Duplicate Protection Active:** You already sent an application to "
                            f"**{prev_sent_rec['recipient_email']}** on `{prev_sent_rec['last_sent_at']}` "
                            f"(Sent {prev_sent_rec['send_count']}x | Last subject: *{prev_sent_rec['last_subject']}*)."
                        )
                    allow_resend_single = st.checkbox(
                        "Allow re-sending to this email anyway",
                        value=False,
                        key=f"allow_dup_{selected_job_id}",
                    )

                send_btn_label = (
                    "📨 Send CV & Proposal & Go to Next ➡️"
                    if auto_advance_on_send
                    else "📨 Send CV & Proposal via Gmail SMTP"
                )
                if st.button(
                    send_btn_label,
                    type="primary",
                    width="stretch",
                    disabled=bool(prev_sent_rec and not allow_resend_single),
                ):
                    if not recipient_email.strip() or "@" not in recipient_email:
                        st.error("Please enter a valid recipient HR email address above.")
                    elif not email_body.strip():
                        st.error("Please generate or enter a proposal email body first.")
                    elif not smtp_email or not smtp_password:
                        st.error("Please configure your Gmail Address & 16-char App Password in the Sidebar or Tab 6 first.")
                    else:
                        if "ATS-Enhanced CV (2-Page PDF)" in att_choice and ats_pdf_b is not None:
                            att_bytes = ats_pdf_b
                            att_name = ats_pdf_name
                        elif "ATS-Enhanced CV (DOCX)" in att_choice and ats_docx_b is not None:
                            att_bytes = ats_docx_b
                            att_name = ats_docx_name
                        else:
                            att_bytes = st.session_state.cv_bytes
                            att_name = st.session_state.cv_filename

                        # Persist any edited HR email, requirements, subject & body before sending
                        api.update_job(
                            selected_job_id,
                            hr_email=recipient_email.strip(),
                            requirements=edited_requirements,
                            proposal_subject=email_subject,
                            proposal_body=email_body,
                        )

                        with st.spinner(f"Sending application with {att_name} to {recipient_email}..."):
                            send_res = api.send_email(
                                smtp_email=smtp_email,
                                smtp_password=smtp_password,
                                smtp_host=smtp_host,
                                smtp_port=int(smtp_port),
                                recipient_email=recipient_email.strip(),
                                subject=email_subject,
                                body=email_body,
                                job_id=selected_job_id,
                                institution_name=sel_job["institution_name"],
                                reply_to=cv.get("email") or smtp_email,
                                cc_self=cc_self,
                                attachment_bytes=att_bytes,
                                attachment_filename=att_name,
                                allow_duplicate=allow_resend_single,
                            )
                        if send_res["ok"]:
                            just_sent_norm = recipient_email.strip().lower()
                            # Automatically pick the NEXT unsent item in the queue (skipping any row with the same HR email)
                            if auto_advance_on_send:
                                next_candidate_id = None
                                ordered_after = filtered_jobs[cur_idx + 1 :] + filtered_jobs[:cur_idx]
                                for cand in ordered_after:
                                    cand_em = (cand.get("hr_email") or "").strip().lower()
                                    if cand["id"] == selected_job_id:
                                        continue
                                    if cand_em and cand_em == just_sent_norm:
                                        continue
                                    if not cand["already_sent_flag"] and not cand["bounced_flag"]:
                                        next_candidate_id = cand["id"]
                                        break
                                if next_candidate_id is not None:
                                    st.session_state["tab3_next_job_id"] = next_candidate_id
                                    next_inst = next(c["institution_name"] for c in filtered_jobs if c["id"] == next_candidate_id)
                                    adv_note = f" Advanced automatically to next institution: **{next_inst}**."
                                else:
                                    adv_note = " 🎉 You reached the end of the queue!"
                            else:
                                st.session_state["tab3_next_job_id"] = selected_job_id
                                adv_note = ""

                            st.session_state["tab3_send_flash"] = (
                                f"✅ {send_res['message']} (Attachment: {att_name}).{adv_note}"
                            )
                            st.rerun()
                        else:
                            st.error(send_res["message"])

            # Bulk Send Section
            st.divider()
            with st.expander("🚀 Batch Generate & Send to Multiple Institutions (with HR Emails)", expanded=False):
                eligible_jobs = [
                    j for j in filtered_jobs
                    if j.get("hr_email")
                    and j.get("status") != "Sent"
                    and (j.get("hr_email") or "").strip().lower() not in sent_email_map
                ]
                already_emailed_count = sum(
                    1 for j in filtered_jobs
                    if j.get("hr_email")
                    and (j.get("status") == "Sent" or (j.get("hr_email") or "").strip().lower() in sent_email_map)
                )
                if already_emailed_count:
                    st.caption(
                        f"🛡️ Duplicate protection automatically excluded **{already_emailed_count}** already-sent institution(s) from batch selection."
                    )
                if not eligible_jobs:
                    st.info("No unsent jobs with HR emails in the current filter. You can manually add HR emails to rows above.")
                else:
                    bulk_ids = st.multiselect(
                        "Select Institutions for Batch Application",
                        options=[j["id"] for j in eligible_jobs],
                        format_func=lambda jid: f"#{jid} {next(x['institution_name'] for x in eligible_jobs if x['id'] == jid)} ({next(x['hr_email'] for x in eligible_jobs if x['id'] == jid)})",
                    )
                    bulk_pdf_b, bulk_pdf_name, _, _ = _get_available_ats_attachments(cv)
                    bulk_use_ats = st.checkbox(
                        "Attach ATS-Enhanced PDF CV (2-Page Recommended)",
                        value=bulk_pdf_b is not None,
                    )
                    if st.button("📨 Auto-Generate Tailored Proposals & Batch Send Selected", disabled=not bulk_ids):
                        if not smtp_email or not smtp_password:
                            st.error("Please configure Gmail SMTP credentials in the Sidebar or Tab 6 first.")
                        else:
                            progress = st.progress(0)
                            sent_ok = 0
                            skipped_dup = 0
                            batch_seen_emails: set[str] = set()
                            for idx, jid in enumerate(bulk_ids):
                                job_row = next(x for x in eligible_jobs if x["id"] == jid)
                                hr_norm = (job_row.get("hr_email") or "").strip().lower()
                                if hr_norm in batch_seen_emails or hr_norm in sent_email_map:
                                    skipped_dup += 1
                                    progress.progress((idx + 1) / len(bulk_ids))
                                    continue

                                prop = api.generate_proposal(
                                    cv_data=cv,
                                    institution_name=job_row["institution_name"],
                                    job_title=job_row["job_title"],
                                    category=job_row["category"],
                                    job_requirements=job_row.get("requirements", ""),
                                    tone="Formal Medical Executive",
                                    job_id=jid,
                                    llm_cfg=llm_cfg,
                                )
                                if bulk_use_ats and bulk_pdf_b is not None:
                                    att_b = bulk_pdf_b
                                    att_n = bulk_pdf_name
                                else:
                                    att_b = st.session_state.cv_bytes
                                    att_n = st.session_state.cv_filename

                                res = api.send_email(
                                    smtp_email=smtp_email,
                                    smtp_password=smtp_password,
                                    smtp_host=smtp_host,
                                    smtp_port=int(smtp_port),
                                    recipient_email=job_row["hr_email"],
                                    subject=prop["subject"],
                                    body=prop["email_body"],
                                    job_id=jid,
                                    institution_name=job_row["institution_name"],
                                    reply_to=cv.get("email") or smtp_email,
                                    cc_self=cc_self,
                                    attachment_bytes=att_b,
                                    attachment_filename=att_n,
                                    allow_duplicate=False,
                                )
                                if res["ok"]:
                                    sent_ok += 1
                                    batch_seen_emails.add(hr_norm)
                                elif res.get("duplicate_blocked"):
                                    skipped_dup += 1
                                progress.progress((idx + 1) / len(bulk_ids))
                                time.sleep(1.5)  # Polite Gmail SMTP throttle
                            skip_note = f" ({skipped_dup} duplicate email(s) skipped)" if skipped_dup else ""
                            st.session_state["tab3_send_flash"] = (
                                f"Batch complete: {sent_ok}/{len(bulk_ids)} applications sent{skip_note}!"
                            )
                            st.rerun()

        # Saved Sent Emails (Duplicate & Bounce Protection List) & Delivery History
        st.divider()
        with st.expander(f"🛡️ Saved Sent & Bounced Emails — Duplicate Protection ({len(saved_sent_list)})", expanded=False):
            sync_c1, sync_c2 = st.columns([1.4, 1.6])
            with sync_c1:
                if st.button("🔄 Check Gmail Inbox for Bounced Emails", width="stretch"):
                    if not smtp_email or not smtp_password:
                        st.error("Configure Gmail SMTP credentials in Sidebar or Tab 6 first.")
                    else:
                        with st.spinner("Scanning Gmail inbox for Mailer-Daemon bounce notifications..."):
                            sync_res = api.sync_bounces(smtp_email, smtp_password)
                        if sync_res.get("ok"):
                            st.session_state["tab3_send_flash"] = sync_res["message"]
                            st.rerun()
                        else:
                            st.error(sync_res.get("message", "Could not scan Gmail bounces."))
            with sync_c2:
                st.caption(
                    "Checks your Gmail inbox (read-only) for `Delivery Status Notification (Failure)` bounce replies "
                    "and automatically flags bounced addresses as **Bounced ❌** so you use their Official Career Portal instead."
                )

            if saved_sent_list:
                for row in saved_sent_list:
                    row.setdefault("delivery_status", "Sent")
                    row.setdefault("bounce_reason", "")
                sent_df = pd.DataFrame(saved_sent_list)[
                    [
                        "recipient_email",
                        "institution_name",
                        "delivery_status",
                        "bounce_reason",
                        "send_count",
                        "last_sent_at",
                    ]
                ]
                st.dataframe(
                    sent_df,
                    width="stretch",
                    hide_index=True,
                    column_config={
                        "recipient_email": "Saved Email",
                        "institution_name": "Institution",
                        "delivery_status": "Delivery",
                        "bounce_reason": "Bounce Reason (if any)",
                        "send_count": "Times Sent",
                        "last_sent_at": "Last Sent (UTC)",
                    },
                )
                d_col1, d_col2, d_col3 = st.columns([1.0, 1.3, 1.3])
                with d_col1:
                    st.download_button(
                        "⬇️ Export Sent/Bounced (.csv)",
                        data=sent_df.to_csv(index=False).encode("utf-8"),
                        file_name="saved_sent_emails.csv",
                        mime="text/csv",
                        width="stretch",
                    )
                with d_col2:
                    mark_b_choice = st.selectbox(
                        "Mark an email as Bounced ❌",
                        options=[""] + [r["recipient_email"] for r in saved_sent_list if r.get("delivery_status") != "Bounced"],
                        key="mark_bounced_sel",
                    )
                    if mark_b_choice and st.button("❌ Flag as Bounced", key="mark_bounced_btn"):
                        api.mark_bounced(mark_b_choice, "Manually marked as bounced (delivery failure received)")
                        st.toast(f"Flagged {mark_b_choice} as Bounced ❌")
                        st.rerun()
                with d_col3:
                    unblock_choice = st.selectbox(
                        "Unblock an email (allow re-sending)",
                        options=[""] + [r["recipient_email"] for r in saved_sent_list],
                        key="unblock_sent_email_sel",
                    )
                    if unblock_choice and st.button("🔓 Remove from Blocklist", key="unblock_sent_btn"):
                        api.remove_sent_recipient(unblock_choice)
                        st.toast(f"Removed {unblock_choice} from duplicate protection list.")
                        st.rerun()
            else:
                st.caption("No job applications sent yet. Every email you send will be automatically saved here to prevent duplicates.")

        with st.expander("📜 Full Email Delivery Log (Including Test & Failed Attempts)", expanded=False):
            logs = api.email_logs()
            if logs:
                st.dataframe(pd.DataFrame(logs), width="stretch", hide_index=True)
            else:
                st.caption("No emails sent yet.")


# ===========================================================================
# TAB 4: ATS CV ENHANCER
# ===========================================================================
with tab_ats:
    st.subheader("✨ Make CV ATS-Friendly (Audit, Keyword Optimization & 2-Page PDF/DOCX Export)")
    st.markdown(
        "Analyzes your CV for ATS compatibility, upgrades passive phrasing into strong clinical/academic action verbs, "
        "enriches domain keywords (strictly without fabricating credentials), and eliminates orphan trailing pages."
    )

    ats_c1, ats_c2 = st.columns([1, 1.4])
    with ats_c1:
        ats_target_role = st.text_input(
            "Target Job Title (optional)",
            value=cv.get("headline", "Senior Registrar in Clinical Pathology"),
        )
    with ats_c2:
        ats_target_reqs = st.text_area(
            "Target Job Requirements / Description (optional — paste to tailor ATS keywords)",
            height=90,
            placeholder="Paste a hospital, medical lab, or university job description here to optimize keyword alignment...",
        )

    if st.button("🚀 Enhance CV for ATS Now", type="primary", width="stretch"):
        with st.spinner("Optimizing CV structure, verbs, ATS keywords, and generating clean 2-page PDF & DOCX..."):
            st.session_state.ats_result = api.enhance_ats(
                cv_data=cv,
                target_role=ats_target_role,
                target_requirements=ats_target_reqs,
                llm_cfg=llm_cfg,
            )
        st.success("ATS-Optimized CV generated! You can download it below AND attach it directly when sending applications in Tab 3.")

    # Show current audit even before clicking enhance
    if st.session_state.ats_result:
        res = st.session_state.ats_result
        b_aud = res["before_audit"]
        a_aud = res["after_audit"]

        mc1, mc2, mc3 = st.columns(3)
        mc1.metric("Original ATS Score", f"{b_aud['score']}/100")
        mc2.metric("Enhanced ATS Score", f"{a_aud['score']}/100", delta=f"+{a_aud['score'] - b_aud['score']}")
        mc3.metric("Output Format", "2-Page Single-Column PDF & DOCX")

        col_b, col_a = st.columns(2)
        with col_b:
            st.markdown("**Issues Fixed from Original CV:**")
            for iss in b_aud.get("issues", []):
                st.markdown(f"- ⚠️ {iss}")
            if not b_aud.get("issues"):
                st.markdown("- ✅ Original CV already had strong structure.")
        with col_a:
            st.markdown("**ATS Strengths After Enhancement:**")
            for s in a_aud.get("strengths", []):
                st.markdown(f"- ✅ {s}")
            if a_aud.get("matched_keywords"):
                st.caption("Matched ATS Keywords: " + ", ".join(a_aud["matched_keywords"][:18]))

        dl1, dl2 = st.columns(2)
        safe_base = (cv.get("full_name") or "Candidate").replace(" ", "_").replace(",", "")
        with dl1:
            st.download_button(
                "⬇️ Download ATS-Friendly CV (PDF)",
                data=res["pdf_bytes"],
                file_name=f"{safe_base}_ATS_Enhanced.pdf",
                mime="application/pdf",
                width="stretch",
            )
        with dl2:
            st.download_button(
                "⬇️ Download ATS-Friendly CV (DOCX)",
                data=res["docx_bytes"],
                file_name=f"{safe_base}_ATS_Enhanced.docx",
                mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                width="stretch",
            )

        st.text_area("ATS-Friendly Plain Text Preview", value=res["plain_text"], height=360)
    elif st.session_state.ats_audit:
        aud = st.session_state.ats_audit
        st.info(f"Current CV ATS Score: **{aud['score']}/100**. Click **Enhance CV for ATS Now** above to optimize.")
        for iss in aud.get("issues", []):
            st.markdown(f"- ⚠️ {iss}")


# ===========================================================================
# TAB 5: STANDALONE PROPOSAL GENERATOR BASED ON JOB REQUIREMENTS
# ===========================================================================
with tab_proposal:
    st.subheader("📝 Generate Tailored Job Proposal Based on Job Requirements")
    p_col1, p_col2, p_col3 = st.columns([1.4, 1.4, 1])
    with p_col1:
        p_inst = st.text_input("Institution Name", placeholder="e.g., King Faisal Specialist Hospital & Research Centre")
    with p_col2:
        p_title = st.text_input(
            "Target Job Title",
            value=st.session_state.selected_titles[0] if st.session_state.selected_titles else "Senior Registrar in Clinical Pathology",
        )
    with p_col3:
        p_cat = st.selectbox("Institution Type", INSTITUTION_CATEGORIES, key="standalone_cat")

    p_reqs = st.text_area(
        "Paste Job Requirements / Qualifications",
        height=140,
        placeholder="Paste the job description & requirements from the hospital, medical lab, pathology lab, or university career page...",
    )
    p_tone = st.selectbox("Tone", ["Formal Medical Executive", "Academic Faculty", "Concise Direct Pitch"], key="standalone_tone")

    if st.button("✨ Generate Custom Proposal & Cover Letter", type="primary", width="stretch"):
        if not p_inst.strip() or not p_title.strip():
            st.error("Please provide both Institution Name and Target Job Title.")
        else:
            with st.spinner("Crafting tailored proposal & cover letter..."):
                sp = api.generate_proposal(
                    cv_data=cv,
                    institution_name=p_inst.strip(),
                    job_title=p_title.strip(),
                    category=p_cat,
                    job_requirements=p_reqs,
                    tone=p_tone,
                    job_id=None,
                    llm_cfg=llm_cfg,
                )
                st.session_state.standalone_proposal = sp
                st.session_state["sp_subj"] = sp["subject"]
                st.session_state["sp_email"] = sp["email_body"]
                st.session_state["sp_cl"] = sp["cover_letter"]
            st.success("Custom proposal & formal cover letter generated!")

    if st.session_state.get("standalone_proposal"):
        sp = st.session_state.standalone_proposal
        st.session_state.setdefault("sp_subj", sp["subject"])
        st.session_state.setdefault("sp_email", sp["email_body"])
        st.session_state.setdefault("sp_cl", sp["cover_letter"])

        sp_subj_val = st.text_input("Generated Email Subject", key="sp_subj")
        c_em, c_cl = st.columns(2)
        with c_em:
            sp_email_val = st.text_area("Application Email Proposal", height=320, key="sp_email")
        with c_cl:
            sp_cl_val = st.text_area("Formal Cover Letter", height=320, key="sp_cl")

        st.download_button(
            "⬇️ Download Formal Cover Letter (.txt)",
            data=sp_cl_val.encode("utf-8"),
            file_name=f"Cover_Letter_{(p_inst or 'Application').replace(' ', '_')}.txt",
            mime="text/plain",
        )

        st.divider()
        st.markdown("#### 📨 Send This Custom Proposal Directly via Gmail SMTP")
        sp_rec_col, sp_att_col = st.columns([1.2, 1.3])
        with sp_rec_col:
            sp_recipient = st.text_input("Recipient HR Email", placeholder="careers@hospital.com", key="sp_recipient")
        with sp_att_col:
            sp_pdf_b, sp_pdf_name, sp_docx_b, sp_docx_name = _get_available_ats_attachments(cv)
            sp_att_opts = [f"Original CV ({st.session_state.cv_filename})"]
            if sp_pdf_b is not None:
                sp_att_opts.insert(0, "ATS-Enhanced CV (2-Page PDF)")
            if sp_docx_b is not None:
                sp_att_opts.append("ATS-Enhanced CV (DOCX)")
            sp_att_choice = st.radio("Attachment", sp_att_opts, horizontal=True, key="sp_att_choice")

        sp_norm = (sp_recipient or "").strip().lower()
        sp_prev_sent = sent_email_map.get(sp_norm) if sp_norm else None
        sp_allow_dup = False
        if sp_prev_sent:
            st.warning(
                f"🛡️ **Duplicate Protection Active:** You already sent an application to "
                f"**{sp_prev_sent['recipient_email']}** on `{sp_prev_sent['last_sent_at']}` "
                f"(Last subject: *{sp_prev_sent['last_subject']}*)."
            )
            sp_allow_dup = st.checkbox("Allow re-sending to this email anyway", value=False, key="sp_allow_dup")

        if st.button(
            "📨 Send Custom Proposal + CV Now",
            type="primary",
            width="stretch",
            disabled=bool(sp_prev_sent and not sp_allow_dup),
        ):
            if not sp_recipient.strip() or "@" not in sp_recipient:
                st.error("Please enter a valid recipient email address.")
            elif not smtp_email or not smtp_password:
                st.error("Please configure your Gmail Address & 16-char App Password in the Sidebar or Tab 6 first.")
            else:
                if "ATS-Enhanced CV (2-Page PDF)" in sp_att_choice and sp_pdf_b is not None:
                    att_b = sp_pdf_b
                    att_n = sp_pdf_name
                elif "ATS-Enhanced CV (DOCX)" in sp_att_choice and sp_docx_b is not None:
                    att_b = sp_docx_b
                    att_n = sp_docx_name
                else:
                    att_b = st.session_state.cv_bytes
                    att_n = st.session_state.cv_filename
                with st.spinner(f"Sending email to {sp_recipient}..."):
                    res = api.send_email(
                        smtp_email=smtp_email,
                        smtp_password=smtp_password,
                        smtp_host=smtp_host,
                        smtp_port=int(smtp_port),
                        recipient_email=sp_recipient.strip(),
                        subject=sp_subj_val,
                        body=sp_email_val,
                        job_id=None,
                        institution_name=p_inst.strip(),
                        reply_to=cv.get("email") or smtp_email,
                        cc_self=cc_self,
                        attachment_bytes=att_b,
                        attachment_filename=att_n,
                        allow_duplicate=sp_allow_dup,
                    )
                if res["ok"]:
                    st.success(f"{res['message']} — Saved to duplicate-protection list!")
                else:
                    st.error(res["message"])


# ===========================================================================
# TAB 6: GMAIL SMTP SETUP GUIDE, CREDENTIALS, DIAGNOSTICS & SELF-TEST
# ===========================================================================
with tab_smtp:
    st.subheader("📧 Gmail SMTP Setup, Credentials & Live Test")
    guide = api.get_smtp_guide()

    st.markdown("### 🔑 Your Gmail SMTP Credentials")
    st.caption("Edit your Gmail address and 16-character App Password here (automatically synced with the sidebar).")

    g_c1, g_c2 = st.columns([1.3, 1.3])
    with g_c1:
        st.text_input(
            "Gmail Address",
            key="t6_smtp_email",
            placeholder="your.email@gmail.com",
            on_change=_sync_smtp_from,
            args=("t6", "smtp_email"),
        )
    with g_c2:
        st.text_input(
            "Gmail App Password (16 characters)",
            key="t6_smtp_password",
            type="password",
            placeholder="xxxx xxxx xxxx xxxx",
            help="Spaces are stripped automatically. Use a 16-character Google App Password (not your normal Gmail password).",
            on_change=_sync_smtp_from,
            args=("t6", "smtp_password"),
        )

    g_c3, g_c4, g_c5 = st.columns([1.2, 0.8, 1.0])
    with g_c3:
        st.text_input(
            "SMTP Host",
            key="t6_smtp_host",
            on_change=_sync_smtp_from,
            args=("t6", "smtp_host"),
        )
    with g_c4:
        st.number_input(
            "SMTP Port",
            key="t6_smtp_port",
            step=1,
            min_value=1,
            max_value=65535,
            help="587 = STARTTLS (Recommended), 465 = SSL",
            on_change=_sync_smtp_from,
            args=("t6", "smtp_port"),
        )
    with g_c5:
        st.markdown("<br>", unsafe_allow_html=True)
        st.checkbox(
            "CC myself on sent applications",
            key="t6_cc_self",
            on_change=_sync_smtp_from,
            args=("t6", "cc_self"),
        )

    # Refresh locals in case Tab 6 inputs were just updated
    smtp_email = st.session_state.smtp_email
    smtp_password = st.session_state.smtp_password
    smtp_host = st.session_state.smtp_host
    smtp_port = int(st.session_state.smtp_port)
    cc_self = bool(st.session_state.cc_self)

    # Live status check of current SMTP inputs
    clean_pw = (smtp_password or "").replace(" ", "")
    sc1, sc2, sc3, sc4 = st.columns(4)
    sc1.metric("Gmail Address", "Ready ✅" if ("@" in (smtp_email or "")) else "Missing ❌")
    sc2.metric("App Password (16 chars)", "Ready ✅" if len(clean_pw) == 16 else f"{len(clean_pw)}/16 chars ⚠️")
    sc3.metric("SMTP Server", smtp_host or "smtp.gmail.com")
    sc4.metric("SMTP Port", f"{smtp_port} ({'STARTTLS' if smtp_port == 587 else 'SSL' if smtp_port == 465 else 'Custom'})")

    st.divider()
    st.markdown("### 🧪 Verify, Save & Send a Live Test Email to Yourself")
    t_col1, t_col2, t_col3 = st.columns(3)

    with t_col1:
        if st.button("🔌 1. Test SMTP Login Only", width="stretch"):
            with st.spinner("Connecting to Gmail SMTP..."):
                res = api.test_smtp(smtp_email, smtp_password, smtp_host, smtp_port)
            if res["ok"]:
                st.success(res["message"])
            else:
                st.error(res["message"])

    with t_col2:
        if st.button("💾 2. Save SMTP to Local .env", width="stretch"):
            if not smtp_email or not smtp_password:
                st.error("Enter Gmail Address and 16-char App Password above first.")
            else:
                saved = api.save_smtp_env(smtp_email, smtp_password, smtp_host, smtp_port)
                st.success(saved["message"])

    with t_col3:
        if st.button("📨 3. Send Test Email + CV to Myself", type="primary", width="stretch"):
            if not smtp_email or not smtp_password:
                st.error("Enter Gmail Address and 16-char App Password above first.")
            else:
                t6_pdf_b, t6_pdf_name, _, _ = _get_available_ats_attachments(cv)
                if t6_pdf_b is not None:
                    test_att_bytes = t6_pdf_b
                    test_att_name = t6_pdf_name
                else:
                    test_att_bytes = st.session_state.cv_bytes
                    test_att_name = st.session_state.cv_filename

                with st.spinner(f"Sending test application email with {test_att_name} to {smtp_email}..."):
                    test_res = api.send_email(
                        smtp_email=smtp_email,
                        smtp_password=smtp_password,
                        smtp_host=smtp_host,
                        smtp_port=smtp_port,
                        recipient_email=smtp_email.strip(),
                        subject=f"[SMTP Test] Job Seeker Ready – {cv.get('full_name', 'Candidate')}",
                        body=(
                            f"Hello,\n\n"
                            f"This is a live test email from your Direct-Career Job Seeker app.\n"
                            f"Your Gmail SMTP connection ({smtp_host}:{smtp_port}) is working properly, "
                            f"and your CV ({test_att_name}) is attached.\n\n"
                            f"You are ready to send real applications from Tab 3 (Found Jobs Table & Send)!"
                        ),
                        job_id=None,
                        reply_to=cv.get("email") or smtp_email,
                        cc_self=False,
                        attachment_bytes=test_att_bytes,
                        attachment_filename=test_att_name,
                        is_test=True,
                    )
                if test_res["ok"]:
                    st.success(f"Test email sent to **{smtp_email}** with attachment **{test_att_name}**! Check your Gmail inbox.")
                else:
                    st.error(test_res["message"])

    st.divider()
    with st.expander("📖 Step-by-Step Google App Password Setup Guide", expanded=False):
        for s in guide["steps"]:
            st.markdown(f"**Step {s['step']}. {s['title']}**  \n{s['details']}")
        st.info(
            "**Important:** Google blocks regular Gmail passwords for SMTP. You MUST generate a **16-character App Password** at "
            "[myaccount.google.com/apppasswords](https://myaccount.google.com/apppasswords) (requires 2-Step Verification enabled)."
        )

    st.markdown("### 🛠️ Common Gmail SMTP Errors & Fixes")
    st.dataframe(pd.DataFrame(guide["troubleshooting"]), width="stretch", hide_index=True)
