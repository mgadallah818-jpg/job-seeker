"""Gmail SMTP Email Sender with CV Attachment Support (STARTTLS / SSL)."""

from __future__ import annotations

import mimetypes
import smtplib
from email.message import EmailMessage
from pathlib import Path
from typing import Any

from backend.config import SMTP_APP_PASSWORD, SMTP_EMAIL, SMTP_HOST, SMTP_PORT


class GmailMailer:
    def __init__(
        self,
        smtp_email: str | None = None,
        smtp_password: str | None = None,
        smtp_host: str = SMTP_HOST,
        smtp_port: int = SMTP_PORT,
    ) -> None:
        self.smtp_email = (smtp_email or SMTP_EMAIL or "").strip()
        # Strip accidental spaces in Google's 16-char app password display format
        self.smtp_password = (smtp_password or SMTP_APP_PASSWORD or "").replace(" ", "").strip()
        self.smtp_host = (smtp_host or "smtp.gmail.com").strip()
        self.smtp_port = int(smtp_port or 587)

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
