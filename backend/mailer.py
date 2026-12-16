"""Gmail SMTP Email Sender with CV Attachment Support (STARTTLS / SSL)."""

from __future__ import annotations

import mimetypes
import os
import smtplib
from email.message import EmailMessage
from pathlib import Path
from typing import Any

from backend.config import BASE_DIR, get_smtp_config


def get_smtp_setup_guide() -> dict[str, Any]:
    """Return structured step-by-step instructions for sending emails via Gmail SMTP."""
    return {
        "provider": "Gmail SMTP",
        "recommended_host": "smtp.gmail.com",
        "recommended_ports": [
            {"port": 587, "security": "STARTTLS (Recommended)"},
            {"port": 465, "security": "SSL/TLS (Fallback if 587 is blocked by firewall)"},
        ],
        "steps": [
            {
                "step": 1,
                "title": "Enable 2-Step Verification on your Google Account",
                "details": "Open https://myaccount.google.com/security -> 'How you sign in to Google' -> turn ON '2-Step Verification'.",
            },
            {
                "step": 2,
                "title": "Generate a 16-Character Gmail App Password",
                "details": (
                    "Open https://myaccount.google.com/apppasswords, enter an app name such as 'Job Seeker', "
                    "click Create, and copy the 16-character password (e.g., 'abcd efgh ijkl mnop'). "
                    "Do NOT use your regular Gmail login password."
                ),
            },
            {
                "step": 3,
                "title": "Enter Credentials in Sidebar or Save to Local .env",
                "details": (
                    "Paste your Gmail address and the 16-character App Password in the sidebar (spaces are stripped automatically). "
                    "Optionally save them to the local .env file (gitignored, never pushed to GitHub)."
                ),
            },
            {
                "step": 4,
                "title": "Test Connection & Send a Test Email to Yourself",
                "details": (
                    "Click 'Test Gmail SMTP Connection' to verify login, then click 'Send Test Email to Myself (with CV)' "
                    "to verify the email and PDF attachment arrive cleanly in your inbox before applying to hospitals/labs/universities."
                ),
            },
        ],
        "troubleshooting": [
            {
                "error": "535 Authentication Failed / Username and Password not accepted",
                "fix": "You used your normal Gmail password instead of a 16-character App Password, or 2-Step Verification is not enabled.",
            },
            {
                "error": "Connection timed out on port 587",
                "fix": "Your network or ISP may block port 587. Switch Port to 465 (SSL) and test again.",
            },
            {
                "error": "Daily sending quota exceeded",
                "fix": "Personal Gmail accounts allow ~500 emails/day. Send in moderate batches (10–30 at a time).",
            },
        ],
    }


def save_smtp_to_local_env(
    smtp_email: str,
    smtp_password: str,
    smtp_host: str = "smtp.gmail.com",
    smtp_port: int = 587,
) -> dict[str, Any]:
    """Persist SMTP settings to local gitignored .env file without touching other keys."""
    env_path = BASE_DIR / ".env"
    existing_lines: list[str] = []
    if env_path.exists():
        existing_lines = env_path.read_text(encoding="utf-8").splitlines()

    updates = {
        "SMTP_HOST": (smtp_host or "smtp.gmail.com").strip(),
        "SMTP_PORT": str(int(smtp_port or 587)),
        "SMTP_EMAIL": (smtp_email or "").strip(),
        "SMTP_APP_PASSWORD": (smtp_password or "").replace(" ", "").strip(),
    }

    written_keys: set[str] = set()
    new_lines: list[str] = []
    for line in existing_lines:
        stripped = line.strip()
        if "=" in stripped and not stripped.startswith("#"):
            k = stripped.split("=", 1)[0].strip()
            if k in updates:
                new_lines.append(f"{k}={updates[k]}")
                written_keys.add(k)
                continue
        new_lines.append(line)

    for k, v in updates.items():
        if k not in written_keys:
            new_lines.append(f"{k}={v}")

    env_path.write_text("\n".join(new_lines).strip() + "\n", encoding="utf-8")
    for k, v in updates.items():
        os.environ[k] = v
    return {"ok": True, "path": str(env_path), "message": f"Saved SMTP settings safely to local {env_path.name} (gitignored)."}


class GmailMailer:
    def __init__(
        self,
        smtp_email: str | None = None,
        smtp_password: str | None = None,
        smtp_host: str | None = None,
        smtp_port: int | None = None,
    ) -> None:
        cfg = get_smtp_config()
        self.smtp_email = (smtp_email or cfg["smtp_email"] or "").strip()
        # Strip accidental spaces in Google's 16-char app password display format
        self.smtp_password = (smtp_password or cfg["smtp_password"] or "").replace(" ", "").strip()
        self.smtp_host = (smtp_host or cfg["smtp_host"] or "smtp.gmail.com").strip()
        self.smtp_port = int(smtp_port or cfg["smtp_port"] or 587)

    def _validate_creds(self) -> tuple[bool, str]:
        if not self.smtp_email or "@" not in self.smtp_email:
            return False, "Missing or invalid Gmail address."
        if not self.smtp_password:
            return False, "Missing Gmail App Password. Generate one at https://myaccount.google.com/apppasswords."
        return True, ""

    def _open_connection(self) -> smtplib.SMTP:
        if self.smtp_port == 465:
            server: smtplib.SMTP = smtplib.SMTP_SSL(self.smtp_host, self.smtp_port, timeout=20)
            server.ehlo()
        else:
            server = smtplib.SMTP(self.smtp_host, self.smtp_port, timeout=20)
            server.ehlo()
            server.starttls()
            server.ehlo()
        server.login(self.smtp_email, self.smtp_password)
        return server

    def test_connection(self) -> dict[str, Any]:
        ok, err = self._validate_creds()
        if not ok:
            return {"ok": False, "message": err}
        try:
            with self._open_connection() as server:
                server.noop()
            return {"ok": True, "message": f"Connected successfully to {self.smtp_host}:{self.smtp_port} as {self.smtp_email}."}
        except smtplib.SMTPAuthenticationError:
            return {
                "ok": False,
                "message": (
                    "Gmail authentication failed. Ensure 2-Step Verification is enabled and you are using a "
                    "16-character Gmail App Password (not your regular Gmail password)."
                ),
            }
        except Exception as exc:
            return {"ok": False, "message": f"SMTP connection error: {exc}"}

    def send_application(
        self,
        recipient_email: str,
        subject: str,
        body: str,
        attachment_bytes: bytes | None = None,
        attachment_filename: str | None = None,
        attachment_path: Path | None = None,
        reply_to: str | None = None,
        cc_self: bool = False,
    ) -> dict[str, Any]:
        ok, err = self._validate_creds()
        if not ok:
            return {"ok": False, "message": err}

        recipient = recipient_email.strip()
        if not recipient or "@" not in recipient:
            return {"ok": False, "message": f"Invalid recipient email: {recipient_email}"}

        msg = EmailMessage()
        msg["From"] = self.smtp_email
        msg["To"] = recipient
        msg["Subject"] = subject.strip()
        if reply_to and "@" in reply_to:
            msg["Reply-To"] = reply_to.strip()
        if cc_self:
            msg["Cc"] = self.smtp_email

        msg.set_content(body)

        if attachment_bytes is None and attachment_path is not None and attachment_path.exists():
            attachment_bytes = attachment_path.read_bytes()
            attachment_filename = attachment_filename or attachment_path.name

        if attachment_bytes and attachment_filename:
            mime_type, _ = mimetypes.guess_type(attachment_filename)
            if mime_type:
                maintype, subtype = mime_type.split("/", 1)
            else:
                maintype, subtype = "application", "octet-stream"
            msg.add_attachment(
                attachment_bytes,
                maintype=maintype,
                subtype=subtype,
                filename=attachment_filename,
            )

        try:
            with self._open_connection() as server:
                server.send_message(msg)
            return {
                "ok": True,
                "message": f"Application sent successfully to {recipient}!",
                "recipient": recipient,
                "attachment": attachment_filename or "",
            }
        except Exception as exc:
            return {"ok": False, "message": f"Failed to send email to {recipient}: {exc}"}
