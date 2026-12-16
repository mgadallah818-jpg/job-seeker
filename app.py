"""Streamlit Frontend for the Direct-Career Medical & Academic Job Seeker."""

from __future__ import annotations

import base64
import time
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
    SMTP_APP_PASSWORD,
    SMTP_EMAIL,
    SMTP_HOST,
    SMTP_PORT,
)
from backend.cv_parser import parse_cv_bytes, parse_cv_file
from backend.database import JobDatabase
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
            r = httpx.get(f"{self.base_url}/health", timeout=1.5)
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
        reply_to: str | None = None,
        cc_self: bool = False,
        attachment_bytes: bytes | None = None,
        attachment_filename: str | None = None,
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
            "reply_to": reply_to,
            "cc_self": cc_self,
            "attachment_filename": attachment_filename,
            "attachment_base64": base64.b64encode(attachment_bytes).decode("ascii") if attachment_bytes else None,
        }
        try:
            r = httpx.post(f"{self.base_url}/email/send", json=payload, timeout=30.0)
            if r.status_code == 200:
                return r.json()
        except Exception:
            pass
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


# ---------------------------------------------------------------------------
# Session State Initialization
# ---------------------------------------------------------------------------
if "backend_url" not in st.session_state:
    st.session_state.backend_url = BACKEND_API_URL

api = BackendClient(st.session_state.backend_url)

if "cv_data" not in st.session_state:
    if DEFAULT_CV_PATH.exists():
        loaded = api.load_default_cv()
        st.session_state.cv_data = loaded["cv"]
        st.session_state.cv_bytes = DEFAULT_CV_PATH.read_bytes()
        st.session_state.cv_filename = DEFAULT_CV_PATH.name
        st.session_state.ats_audit = loaded["ats_audit"]
        st.session_state.job_titles = loaded["job_titles"]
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
                st.session_state.ats_result = None
            st.success(f"Loaded: {uploaded.name}")
    elif st.session_state.cv_filename:
        st.caption(f"Active CV: **{st.session_state.cv_filename}**")

    st.divider()
    st.subheader("📧 Gmail SMTP Setup")
    smtp_email = st.text_input("Gmail Address", value=SMTP_EMAIL, placeholder="your.email@gmail.com")
    smtp_password = st.text_input(
        "Gmail App Password (16 chars)",
        value=SMTP_APP_PASSWORD,
        type="password",
        help="Enable 2-Step Verification on Google Account, then create an App Password at myaccount.google.com/apppasswords.",
    )
    col_h, col_p = st.columns([2, 1])
    with col_h:
        smtp_host = st.text_input("SMTP Host", value=SMTP_HOST)
    with col_p:
        smtp_port = st.number_input("Port", value=int(SMTP_PORT), step=1)
    cc_self = st.checkbox("CC myself on sent applications", value=True)

    if st.button("🔌 Test Gmail SMTP Connection", width="stretch"):
        with st.spinner("Testing SMTP login..."):
            res = api.test_smtp(smtp_email, smtp_password, smtp_host, int(smtp_port))
        if res["ok"]:
            st.success(res["message"])
        else:
            st.error(res["message"])

    st.caption("Need help? Open **Tab 6: Gmail SMTP Setup & Test** for step-by-step instructions & test sending.")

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
st.markdown(
    '<span class="badge-direct">Direct Official Websites Only — Recruitment Platforms Strictly Excluded</span>',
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
        st.session_state.selected_titles = st.multiselect(
            "Active Target Job Titles Used for Career Page Matching",
            options=all_title_names,
            default=[t for t in st.session_state.selected_titles if t in all_title_names] or all_title_names,
        )

        custom_title = st.text_input("Add an extra custom job title (optional)", placeholder="e.g., Chief of Pathology")
        if st.button("➕ Add Custom Title") and custom_title.strip():
            ct = custom_title.strip()
            if ct not in st.session_state.selected_titles:
                st.session_state.job_titles.append(
                    {
                        "title": ct,
                        "sector": "Hospital",
                        "seniority": "Custom",
                        "match_reason": "User-added target title",
                        "search_keywords": [w.lower() for w in ct.split() if len(w) > 3],
                    }
                )
                st.session_state.selected_titles.append(ct)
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
    st.subheader("📊 Found Jobs & Direct Institutional Portals")
    all_stored_jobs = api.list_jobs()

    if not all_stored_jobs:
        st.info("No jobs discovered yet. Go to **Tab 2: City Direct Career Search** and run a search first.")
    else:
        f1, f2, f3, f4 = st.columns([1.2, 1.2, 1.2, 1])
        cities = sorted({j["city"] for j in all_stored_jobs if j.get("city")})
        with f1:
            city_filter = st.selectbox("City", ["All"] + cities)
        with f2:
            cat_filter = st.selectbox("Category", ["All"] + INSTITUTION_CATEGORIES)
        with f3:
            status_filter = st.selectbox("Status", ["All", "New", "Proposal Ready", "Sent", "Failed"])
        with f4:
            only_with_email = st.checkbox("Only with HR Email", value=False)

        search_kw = st.text_input("Filter by institution or job title", placeholder="e.g., KFSH, Al Borg, Pathology, University")

        filtered_jobs = []
        for j in all_stored_jobs:
            if city_filter != "All" and j["city"] != city_filter:
                continue
            if cat_filter != "All" and j["category"] != cat_filter:
                continue
            if status_filter != "All" and j["status"] != status_filter:
                continue
            if only_with_email and not j.get("hr_email"):
                continue
            if search_kw.strip():
                q = search_kw.strip().lower()
                if q not in j["institution_name"].lower() and q not in j["job_title"].lower():
                    continue
            filtered_jobs.append(j)

        st.caption(f"Showing **{len(filtered_jobs)}** of **{len(all_stored_jobs)}** saved direct-career entries.")

        if filtered_jobs:
            jobs_df = pd.DataFrame(filtered_jobs)
            st.dataframe(
                jobs_df[
                    [
                        "id",
                        "institution_name",
                        "category",
                        "city",
                        "job_title",
                        "hr_email",
                        "match_score",
                        "career_page_url",
                        "status",
                    ]
                ],
                width="stretch",
                hide_index=True,
                column_config={
                    "id": st.column_config.NumberColumn("ID", width="small"),
                    "institution_name": "Institution",
                    "category": "Type",
                    "city": "City",
                    "job_title": "Job / Portal Title",
                    "hr_email": "Direct HR Email",
                    "match_score": st.column_config.ProgressColumn("Match %", min_value=0, max_value=100),
                    "career_page_url": st.column_config.LinkColumn("Official Career Page"),
                    "status": "Status",
                },
            )

            st.divider()
            st.subheader("✉️ Tailor Proposal & Send CV for a Selected Job")

            job_labels = {
                j["id"]: f"#{j['id']} | [{j['category']}] {j['institution_name']} — {j['job_title'][:55]} ({j['status']})"
                for j in filtered_jobs
            }
            selected_job_id = st.selectbox(
                "Select a Job / Institution to Apply To",
                options=list(job_labels.keys()),
                format_func=lambda jid: job_labels[jid],
            )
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

                # Choose which CV attachment to send
                att_options = [f"Original CV ({st.session_state.cv_filename})"]
                if st.session_state.ats_result is not None:
                    att_options.insert(0, "ATS-Enhanced CV (2-Page PDF) [Recommended]")
                    att_options.append("ATS-Enhanced CV (DOCX)")
                att_choice = st.radio("CV Attachment to Send", att_options, horizontal=True)

                if st.button("📨 Send CV & Proposal via Gmail SMTP", type="primary", width="stretch"):
                    if not recipient_email.strip() or "@" not in recipient_email:
                        st.error("Please enter a valid recipient HR email address above.")
                    elif not email_body.strip():
                        st.error("Please generate or enter a proposal email body first.")
                    elif not smtp_email or not smtp_password:
                        st.error("Please configure your Gmail Address & 16-char App Password in the sidebar first.")
                    else:
                        if "ATS-Enhanced CV (2-Page PDF)" in att_choice and st.session_state.ats_result:
                            att_bytes = st.session_state.ats_result["pdf_bytes"]
                            att_name = f"{cv.get('full_name', 'Candidate').replace(' ', '_')}_ATS_CV.pdf"
                        elif "ATS-Enhanced CV (DOCX)" in att_choice and st.session_state.ats_result:
                            att_bytes = st.session_state.ats_result["docx_bytes"]
                            att_name = f"{cv.get('full_name', 'Candidate').replace(' ', '_')}_ATS_CV.docx"
                        else:
                            att_bytes = st.session_state.cv_bytes
                            att_name = st.session_state.cv_filename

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
                                reply_to=cv.get("email") or smtp_email,
                                cc_self=cc_self,
                                attachment_bytes=att_bytes,
                                attachment_filename=att_name,
                            )
                        if send_res["ok"]:
                            st.success(send_res["message"])
                            st.rerun()
                        else:
                            st.error(send_res["message"])

            # Bulk Send Section
            st.divider()
            with st.expander("🚀 Batch Generate & Send to Multiple Institutions (with HR Emails)", expanded=False):
                eligible_jobs = [j for j in filtered_jobs if j.get("hr_email") and j.get("status") != "Sent"]
                if not eligible_jobs:
                    st.info("No unsent jobs with HR emails in the current filter. You can manually add HR emails to rows above.")
                else:
                    bulk_ids = st.multiselect(
                        "Select Institutions for Batch Application",
                        options=[j["id"] for j in eligible_jobs],
                        format_func=lambda jid: f"#{jid} {next(x['institution_name'] for x in eligible_jobs if x['id'] == jid)} ({next(x['hr_email'] for x in eligible_jobs if x['id'] == jid)})",
                    )
                    bulk_use_ats = st.checkbox(
                        "Attach ATS-Enhanced PDF CV (if generated)",
                        value=st.session_state.ats_result is not None,
                    )
                    if st.button("📨 Auto-Generate Tailored Proposals & Batch Send Selected", disabled=not bulk_ids):
                        if not smtp_email or not smtp_password:
                            st.error("Please configure Gmail SMTP credentials in the sidebar first.")
                        else:
                            progress = st.progress(0)
                            sent_ok = 0
                            for idx, jid in enumerate(bulk_ids):
                                job_row = next(x for x in eligible_jobs if x["id"] == jid)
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
                                if bulk_use_ats and st.session_state.ats_result:
                                    att_b = st.session_state.ats_result["pdf_bytes"]
                                    att_n = f"{cv.get('full_name', 'Candidate').replace(' ', '_')}_ATS_CV.pdf"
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
                                    reply_to=cv.get("email") or smtp_email,
                                    cc_self=cc_self,
                                    attachment_bytes=att_b,
                                    attachment_filename=att_n,
                                )
                                if res["ok"]:
                                    sent_ok += 1
                                progress.progress((idx + 1) / len(bulk_ids))
                                time.sleep(1.5)  # Polite Gmail SMTP throttle
                            st.success(f"Batch complete: {sent_ok}/{len(bulk_ids)} applications sent successfully.")
                            st.rerun()

        # Email delivery history
        st.divider()
        with st.expander("📜 Sent Applications & Email Delivery Log", expanded=False):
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
            sp_att_opts = [f"Original CV ({st.session_state.cv_filename})"]
            if st.session_state.ats_result is not None:
                sp_att_opts.insert(0, "ATS-Enhanced CV (2-Page PDF)")
            sp_att_choice = st.radio("Attachment", sp_att_opts, horizontal=True, key="sp_att_choice")

        if st.button("📨 Send Custom Proposal + CV Now", type="primary", width="stretch"):
            if not sp_recipient.strip() or "@" not in sp_recipient:
                st.error("Please enter a valid recipient email address.")
            elif not smtp_email or not smtp_password:
                st.error("Please configure your Gmail Address & 16-char App Password in the sidebar (see Tab 6 for step-by-step setup).")
            else:
                if "ATS-Enhanced CV" in sp_att_choice and st.session_state.ats_result:
                    att_b = st.session_state.ats_result["pdf_bytes"]
                    att_n = f"{cv.get('full_name', 'Candidate').replace(' ', '_')}_ATS_CV.pdf"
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
                        reply_to=cv.get("email") or smtp_email,
                        cc_self=cc_self,
                        attachment_bytes=att_b,
                        attachment_filename=att_n,
                    )
                if res["ok"]:
                    st.success(res["message"])
                else:
                    st.error(res["message"])


# ===========================================================================
# TAB 6: GMAIL SMTP SETUP GUIDE, DIAGNOSTICS & SELF-TEST
# ===========================================================================
with tab_smtp:
    st.subheader("📧 How to Send Applications via Gmail SMTP (Step-by-Step Guide & Live Test)")
    guide = api.get_smtp_guide()

    # Live status check of current sidebar SMTP inputs
    clean_pw = (smtp_password or "").replace(" ", "")
    sc1, sc2, sc3, sc4 = st.columns(4)
    sc1.metric("Gmail Address", "Ready ✅" if ("@" in (smtp_email or "")) else "Missing ❌")
    sc2.metric("App Password (16 chars)", "Ready ✅" if len(clean_pw) == 16 else f"{len(clean_pw)}/16 chars ⚠️")
    sc3.metric("SMTP Server", smtp_host or "smtp.gmail.com")
    sc4.metric("SMTP Port", f"{int(smtp_port)} ({'STARTTLS' if int(smtp_port) == 587 else 'SSL' if int(smtp_port) == 465 else 'Custom'})")

    st.markdown("### Step-by-Step Setup")
    for s in guide["steps"]:
        st.markdown(f"**Step {s['step']}. {s['title']}**  \n{s['details']}")

    st.info(
        "**Important:** Google blocks regular Gmail passwords for SMTP. You MUST generate a **16-character App Password** at "
        "[myaccount.google.com/apppasswords](https://myaccount.google.com/apppasswords) (requires 2-Step Verification enabled)."
    )

    st.divider()
    st.markdown("### 🧪 Verify & Send a Live Test Email to Yourself")
    t_col1, t_col2, t_col3 = st.columns(3)

    with t_col1:
        if st.button("🔌 1. Test SMTP Login Only", width="stretch"):
            with st.spinner("Connecting to Gmail SMTP..."):
                res = api.test_smtp(smtp_email, smtp_password, smtp_host, int(smtp_port))
            if res["ok"]:
                st.success(res["message"])
            else:
                st.error(res["message"])

    with t_col2:
        if st.button("💾 2. Save SMTP to Local .env", width="stretch"):
            if not smtp_email or not smtp_password:
                st.error("Enter Gmail Address and 16-char App Password in the sidebar first.")
            else:
                saved = api.save_smtp_env(smtp_email, smtp_password, smtp_host, int(smtp_port))
                st.success(saved["message"])

    with t_col3:
        if st.button("📨 3. Send Test Email + CV to Myself", type="primary", width="stretch"):
            if not smtp_email or not smtp_password:
                st.error("Enter Gmail Address and 16-char App Password in the sidebar first.")
            else:
                if st.session_state.ats_result is not None:
                    test_att_bytes = st.session_state.ats_result["pdf_bytes"]
                    test_att_name = f"{cv.get('full_name', 'Candidate').replace(' ', '_')}_ATS_CV.pdf"
                else:
                    test_att_bytes = st.session_state.cv_bytes
                    test_att_name = st.session_state.cv_filename

                with st.spinner(f"Sending test application email with {test_att_name} to {smtp_email}..."):
                    test_res = api.send_email(
                        smtp_email=smtp_email,
                        smtp_password=smtp_password,
                        smtp_host=smtp_host,
                        smtp_port=int(smtp_port),
                        recipient_email=smtp_email.strip(),
                        subject=f"[SMTP Test] Job Seeker Ready – {cv.get('full_name', 'Candidate')}",
                        body=(
                            f"Hello,\n\n"
                            f"This is a live test email from your Direct-Career Job Seeker app.\n"
                            f"Your Gmail SMTP connection ({smtp_host}:{int(smtp_port)}) is working properly, "
                            f"and your CV ({test_att_name}) is attached.\n\n"
                            f"You are ready to send real applications from Tab 3 (Found Jobs Table & Send)!"
                        ),
                        job_id=None,
                        reply_to=cv.get("email") or smtp_email,
                        cc_self=False,
                        attachment_bytes=test_att_bytes,
                        attachment_filename=test_att_name,
                    )
                if test_res["ok"]:
                    st.success(f"Test email sent to **{smtp_email}** with attachment **{test_att_name}**! Check your Gmail inbox.")
                else:
                    st.error(test_res["message"])

    st.divider()
    st.markdown("### 🛠️ Common Gmail SMTP Errors & Fixes")
    st.dataframe(pd.DataFrame(guide["troubleshooting"]), width="stretch", hide_index=True)
