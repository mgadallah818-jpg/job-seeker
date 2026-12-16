"""Pre-send Email Verification (Syntax, Placeholder, DNS MX, Role Quality) & Gmail Bounce Scanner."""

from __future__ import annotations

import email
import functools
import imaplib
import re
import shutil
import subprocess
from email.header import decode_header
from typing import Any
from urllib.parse import urlparse

import httpx

from backend.config import get_smtp_config

EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,12}$")
EMAIL_EXTRACT_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,12}\b")

PLACEHOLDER_DOMAINS = {
    "company.com",
    "example.com",
    "example.org",
    "example.net",
    "domain.com",
    "yourdomain.com",
    "yoursite.com",
    "website.com",
    "email.com",
    "test.com",
    "mail.com",
    "sample.com",
    "localhost",
    "sentry.io",
    "wixpress.com",
}

HR_EXACT_TOKENS = {
    "hr",
    "hrd",
    "hrs",
    "tndhr",
    "cv",
    "cvs",
    "job",
    "jobs",
    "career",
    "careers",
    "recruit",
    "recruitment",
    "recruiting",
    "re",
    "talent",
    "hiring",
    "employment",
    "apply",
    "application",
    "applications",
    "faculty",
    "academic",
    "physician",
    "medical",
    "medaffairs",
    "personnel",
    "staffing",
    "join",
}

GENERAL_ROLE_TOKENS = {
    "info",
    "contact",
    "contactus",
    "inquiry",
    "inquiries",
    "admin",
    "office",
    "reception",
    "dean",
    "deanship",
    "pathology",
    "laboratory",
    "lab",
    "hospital",
    "support",
    "helpdesk",
}

NON_HR_TOKENS = {
    "invest",
    "investor",
    "investors",
    "ir",
    "sales",
    "marketing",
    "billing",
    "invoice",
    "accounts",
    "finance",
    "press",
    "media",
    "pr",
    "privacy",
    "legal",
    "abuse",
    "webmaster",
    "postmaster",
    "noreply",
    "no-reply",
    "donotreply",
    "security",
    "complaints",
    "patientexperience",
    "appointments",
    "booking",
    "itsupport",
    "ithelp",
    "helpdesk",
}


def _extract_root_domain(url_or_domain: str) -> str:
    if not url_or_domain:
        return ""
    text = url_or_domain.strip().lower()
    if "://" in text:
        host = urlparse(text).netloc.lower()
    elif "@" in text:
        host = text.split("@", 1)[1]
    else:
        host = text
    host = host.split(":", 1)[0]
    if host.startswith("www."):
        host = host[4:]
    return host


def _same_org_domain(email_domain: str, website_url: str) -> bool:
    if not email_domain or not website_url:
        return True
    dom_a = _extract_root_domain(email_domain)
    dom_b = _extract_root_domain(website_url)
    if not dom_a or not dom_b:
        return True
    parts_a = dom_a.split(".")
    parts_b = dom_b.split(".")
    suffix_len = 3 if (len(parts_a) >= 3 and parts_a[-1] in {"sa", "eg", "ae", "uk", "au", "qa", "kw"}) else 2
    return ".".join(parts_a[-suffix_len:]) == ".".join(parts_b[-suffix_len:])


@functools.lru_cache(maxsize=256)
def lookup_mx_records(domain: str) -> tuple[str, ...]:
    """Return sorted MX hostnames for a domain using `dig` with Google DoH fallback."""
    dom = domain.strip().lower().rstrip(".")
    if not dom or "." not in dom:
        return ()

    mx_entries: list[tuple[int, str]] = []
    if shutil.which("dig"):
        try:
            res = subprocess.run(
                ["dig", "+short", "+time=2", "+tries=1", "MX", dom],
                capture_output=True,
                text=True,
                timeout=3,
            )
            for line in res.stdout.strip().splitlines():
                parts = line.strip().split()
                if len(parts) == 2 and parts[0].isdigit():
                    host = parts[1].rstrip(".")
                    if host:
                        mx_entries.append((int(parts[0]), host))
        except Exception:
            pass

    if not mx_entries:
        try:
            r = httpx.get(
                "https://dns.google/resolve",
                params={"name": dom, "type": "MX"},
                timeout=3.0,
            )
            if r.status_code == 200:
                for ans in r.json().get("Answer", []):
                    data = str(ans.get("data", "")).strip()
                    parts = data.split()
                    if len(parts) == 2 and parts[0].isdigit():
                        host = parts[1].rstrip(".")
                        if host:
                            mx_entries.append((int(parts[0]), host))
        except Exception:
            pass

    mx_entries.sort(key=lambda x: x[0])
    return tuple(h for _, h in mx_entries)


def classify_email_role(addr: str) -> str:
    """Classify local-part into hr_direct, general_info, non_hr, or personal_or_unknown."""
    local = addr.split("@", 1)[0].strip().lower()
    tokens = [t for t in re.split(r"[._\-+]+", local) if t]
    token_set = set(tokens)

    if token_set & NON_HR_TOKENS:
        return "non_hr"
    if token_set & HR_EXACT_TOKENS or any(
        local.startswith(p) for p in ("career", "recruit", "hiring", "talent", "employ", "medrecruit")
    ):
        return "hr_direct"
    if token_set & GENERAL_ROLE_TOKENS:
        return "general_info"
    return "personal_or_unknown"


def verify_email_address(recipient_email: str, website_url: str = "") -> dict[str, Any]:
    """
    Validate an email address BEFORE sending to avoid bounces & wasted emails:
    - Syntax check
    - Placeholder / template domain check (e.g., Info@company.com)
    - Live DNS MX record lookup
    - Role classification (HR direct vs general info vs personal/non-HR)
    - Institutional domain alignment check
    """
    addr = (recipient_email or "").strip()
    if not addr or not EMAIL_RE.match(addr):
        return {
            "email": addr,
            "deliverable": False,
            "risk": "high",
            "role_type": "invalid",
            "mx_records": [],
            "reason": "Invalid email syntax.",
            "recommendation": "Enter a valid HR email or apply directly via the official career portal.",
        }

    domain = addr.split("@", 1)[1].lower()
    if domain in PLACEHOLDER_DOMAINS:
        return {
            "email": addr,
            "deliverable": False,
            "risk": "high",
            "role_type": "placeholder",
            "mx_records": [],
            "reason": f"'{domain}' is a fake/template placeholder domain scraped from website boilerplate.",
            "recommendation": "Do NOT email this address. Use the institution's official career portal or real HR email.",
        }

    mx_records = lookup_mx_records(domain)
    if not mx_records:
        return {
            "email": addr,
            "deliverable": False,
            "risk": "high",
            "role_type": "no_mx",
            "mx_records": [],
            "reason": f"Domain '{domain}' has NO mail server (MX record) — any email sent here will bounce.",
            "recommendation": "Use the institution's official career portal or verify the correct domain spelling.",
        }

    role_type = classify_email_role(addr)
    domain_matches = _same_org_domain(domain, website_url) if website_url else True

    if role_type == "non_hr":
        return {
            "email": addr,
            "deliverable": True,
            "risk": "medium",
            "role_type": role_type,
            "mx_records": mx_records[:3],
            "reason": f"Domain accepts mail (MX OK), but '{addr}' looks like a non-HR mailbox (investor/sales/support).",
            "recommendation": "Look for a careers/HR email on the career page or apply directly via the official portal.",
        }

    if role_type == "personal_or_unknown":
        return {
            "email": addr,
            "deliverable": True,
            "risk": "medium",
            "role_type": role_type,
            "mx_records": mx_records[:3],
            "reason": (
                f"Domain accepts mail (MX OK), but '{addr}' looks like an individual staff email rather than an HR inbox "
                "(may bounce if staff left or reject unsolicited CVs)."
            ),
            "recommendation": "Verify this is the intended contact, or use the institution's official career portal.",
        }

    if not domain_matches:
        return {
            "email": addr,
            "deliverable": True,
            "risk": "medium",
            "role_type": role_type,
            "mx_records": mx_records[:3],
            "reason": f"Mail server exists (MX OK), but '{domain}' differs from website '{_extract_root_domain(website_url)}'.",
            "recommendation": "Confirm this is the official group recruitment domain (or apply via the portal).",
        }

    if role_type == "general_info":
        return {
            "email": addr,
            "deliverable": True,
            "risk": "low",
            "role_type": role_type,
            "mx_records": mx_records[:3],
            "reason": f"Valid mail server (MX OK). '{addr}' is a general inquiry inbox — request forwarding to Medical Recruitment / HR.",
            "recommendation": "Safe to send; also submit via the official career portal if available.",
        }

    return {
        "email": addr,
        "deliverable": True,
        "risk": "low",
        "role_type": "hr_direct",
        "mx_records": mx_records[:3],
        "reason": f"Valid HR/Recruitment email & active mail server ({mx_records[0]}).",
        "recommendation": "Good to send! Note: some large hospital groups disable legacy email inboxes in favor of their online portal.",
    }


def _decode_mime_header(value: str) -> str:
    if not value:
        return ""
    parts = decode_header(value)
    decoded = []
    for chunk, charset in parts:
        if isinstance(chunk, bytes):
            decoded.append(chunk.decode(charset or "utf-8", errors="ignore"))
        else:
            decoded.append(str(chunk))
    return "".join(decoded)


def scan_gmail_bounces(
    smtp_email: str | None = None,
    smtp_password: str | None = None,
    max_messages: int = 40,
) -> dict[str, Any]:
    """
    On-demand read-only scan of Gmail IMAP for Mailer-Daemon / Delivery Status Notification
    bounce messages, returning the bounced recipient emails and diagnostic reasons.
    """
    cfg = get_smtp_config()
    user = (smtp_email or cfg["smtp_email"] or "").strip()
    pw = (smtp_password or cfg["smtp_password"] or "").replace(" ", "").strip()
    if not user or not pw:
        return {"ok": False, "bounces": [], "message": "Missing Gmail credentials."}

    bounces: list[dict[str, str]] = []
    seen_pairs: set[tuple[str, str]] = set()
    user_low = user.lower()

    try:
        mail = imaplib.IMAP4_SSL("imap.gmail.com", 993, timeout=15)
        mail.login(user, pw)
        mail.select("INBOX", readonly=True)

        # Search strictly for automated delivery failure bounce notices
        status, data = mail.search(None, '(OR FROM "mailer-daemon" SUBJECT "Delivery Status Notification")')
        if status != "OK" or not data or not data[0]:
            mail.logout()
            return {"ok": True, "bounces": [], "message": "No delivery failure bounces found in Gmail inbox."}

        msg_ids = data[0].split()[-max_messages:]
        for mid in reversed(msg_ids):
            st, msg_data = mail.fetch(mid, "(RFC822)")
            if st != "OK" or not msg_data:
                continue
            raw_bytes = None
            for part in msg_data:
                if isinstance(part, tuple) and len(part) >= 2:
                    raw_bytes = part[1]
                    break
            if not raw_bytes:
                continue

            msg = email.message_from_bytes(raw_bytes)
            subj = _decode_mime_header(msg.get("Subject", ""))
            date_hdr = msg.get("Date", "")
            failed_header = msg.get("X-Failed-Recipients", "")

            body_chunks: list[str] = []
            if msg.is_multipart():
                for sub in msg.walk():
                    ctype = sub.get_content_type()
                    if ctype in ("text/plain", "message/delivery-status"):
                        payload = sub.get_payload(decode=True)
                        if payload:
                            body_chunks.append(payload.decode(sub.get_content_charset() or "utf-8", errors="ignore"))
            else:
                payload = msg.get_payload(decode=True)
                if payload:
                    body_chunks.append(payload.decode(msg.get_content_charset() or "utf-8", errors="ignore"))

            full_body = "\n".join(body_chunks)

            # Extract failed recipient(s)
            candidates: list[str] = []
            if failed_header:
                candidates.extend(EMAIL_EXTRACT_RE.findall(failed_header))
            for m in re.findall(r"Final-Recipient:\s*rfc822;\s*([^\s\r\n]+)", full_body, re.I):
                candidates.extend(EMAIL_EXTRACT_RE.findall(m))
            if not candidates:
                for m in re.findall(
                    r"(?:wasn't delivered to|could not be delivered to|Address not found[^@]*|Recipient address rejected[^@]*)\s*<?([A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,12})>?",
                    full_body,
                    re.I,
                ):
                    candidates.append(m)

            # Extract concise diagnostic reason
            reason = ""
            diag_m = re.search(r"Diagnostic-Code:\s*smtp;\s*([^\r\n]+)", full_body, re.I)
            if diag_m:
                reason = diag_m.group(1).strip()[:220]
            else:
                code_m = re.search(r"(5\d\d\s+[^\r\n]{5,180})", full_body)
                if code_m:
                    reason = code_m.group(1).strip()[:220]
                elif "address not found" in full_body.lower():
                    reason = "Address not found (mailbox does not exist on recipient server)."
                elif "blocked" in full_body.lower() or "rejected" in full_body.lower():
                    reason = "Message rejected or blocked by recipient mail server."
                else:
                    reason = subj or "Delivery failed (bounced by recipient server)."

            for cand in candidates:
                c_low = cand.strip().lower()
                if not c_low or c_low == user_low or "mailer-daemon" in c_low or "googlemail.com" in c_low:
                    continue
                pair = (c_low, date_hdr)
                if pair in seen_pairs:
                    continue
                seen_pairs.add(pair)
                bounces.append(
                    {
                        "recipient_email": cand.strip(),
                        "reason": reason,
                        "date": date_hdr,
                        "subject": subj,
                    }
                )

        mail.logout()
        return {
            "ok": True,
            "bounces": bounces,
            "message": f"Scanned recent delivery notices: found {len(bounces)} bounced email(s).",
        }
    except imaplib.IMAP4.error as exc:
        return {"ok": False, "bounces": [], "message": f"Gmail IMAP error (ensure IMAP is enabled in Gmail settings): {exc}"}
    except Exception as exc:
        return {"ok": False, "bounces": [], "message": f"Failed to scan Gmail bounces: {exc}"}
