"""SQLite persistence layer for discovered jobs, proposals, and sent applications."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from backend.config import DB_PATH


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def normalize_email(email: str | None) -> str:
    return (email or "").strip().lower()


class JobDatabase:
    def __init__(self, db_path: Path = DB_PATH) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS jobs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    city TEXT NOT NULL,
                    institution_name TEXT NOT NULL,
                    category TEXT NOT NULL,
                    website_url TEXT NOT NULL,
                    career_page_url TEXT NOT NULL,
                    job_title TEXT NOT NULL,
                    job_url TEXT NOT NULL,
                    hr_email TEXT DEFAULT '',
                    all_emails TEXT DEFAULT '[]',
                    requirements TEXT DEFAULT '',
                    matched_titles TEXT DEFAULT '[]',
                    match_score REAL DEFAULT 0.0,
                    source TEXT DEFAULT 'direct_crawl',
                    status TEXT DEFAULT 'New',
                    proposal_subject TEXT DEFAULT '',
                    proposal_body TEXT DEFAULT '',
                    cover_letter TEXT DEFAULT '',
                    sent_at TEXT DEFAULT '',
                    discovered_at TEXT NOT NULL,
                    UNIQUE(institution_name, job_title, job_url)
                );

                CREATE TABLE IF NOT EXISTS email_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    job_id INTEGER,
                    recipient_email TEXT NOT NULL,
                    subject TEXT NOT NULL,
                    attachment_name TEXT DEFAULT '',
                    status TEXT NOT NULL,
                    error_message TEXT DEFAULT '',
                    sent_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS sent_recipients (
                    recipient_email_lower TEXT PRIMARY KEY,
                    recipient_email TEXT NOT NULL,
                    institution_name TEXT DEFAULT '',
                    last_subject TEXT DEFAULT '',
                    last_job_id INTEGER,
                    send_count INTEGER DEFAULT 1,
                    first_sent_at TEXT NOT NULL,
                    last_sent_at TEXT NOT NULL,
                    delivery_status TEXT DEFAULT 'Sent',
                    bounce_reason TEXT DEFAULT ''
                );
                """
            )
            # Safe migration for existing sent_recipients tables
            sr_cols = {r["name"] for r in conn.execute("PRAGMA table_info(sent_recipients)").fetchall()}
            if "delivery_status" not in sr_cols:
                conn.execute("ALTER TABLE sent_recipients ADD COLUMN delivery_status TEXT DEFAULT 'Sent'")
            if "bounce_reason" not in sr_cols:
                conn.execute("ALTER TABLE sent_recipients ADD COLUMN bounce_reason TEXT DEFAULT ''")
            # Backfill sent_recipients from any historical non-test Sent logs
            conn.execute(
                """
                INSERT OR IGNORE INTO sent_recipients (
                    recipient_email_lower, recipient_email, institution_name,
                    last_subject, last_job_id, send_count, first_sent_at, last_sent_at
                )
                SELECT
                    lower(trim(el.recipient_email)),
                    trim(el.recipient_email),
                    COALESCE(j.institution_name, ''),
                    el.subject,
                    el.job_id,
                    COUNT(*),
                    MIN(el.sent_at),
                    MAX(el.sent_at)
                FROM email_logs el
                LEFT JOIN jobs j ON j.id = el.job_id
                WHERE el.status = 'Sent'
                  AND trim(el.recipient_email) != ''
                  AND el.subject NOT LIKE '[SMTP Test]%'
                  AND el.subject NOT LIKE '[Verified]%'
                GROUP BY lower(trim(el.recipient_email))
                """
            )

    def upsert_jobs(self, jobs: list[dict[str, Any]]) -> list[dict[str, Any]]:
        now = _now_iso()
        with self._connect() as conn:
            for item in jobs:
                all_emails = json.dumps(item.get("all_emails", []))
                matched_titles = json.dumps(item.get("matched_titles", []))
                conn.execute(
                    """
                    INSERT INTO jobs (
                        city, institution_name, category, website_url, career_page_url,
                        job_title, job_url, hr_email, all_emails, requirements,
                        matched_titles, match_score, source, status, discovered_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(institution_name, job_title, job_url) DO UPDATE SET
                        city=excluded.city,
                        category=excluded.category,
                        website_url=excluded.website_url,
                        career_page_url=excluded.career_page_url,
                        hr_email=CASE WHEN excluded.hr_email != '' THEN excluded.hr_email ELSE jobs.hr_email END,
                        all_emails=CASE WHEN excluded.all_emails != '[]' THEN excluded.all_emails ELSE jobs.all_emails END,
                        requirements=CASE WHEN length(excluded.requirements) > length(jobs.requirements) THEN excluded.requirements ELSE jobs.requirements END,
                        matched_titles=excluded.matched_titles,
                        match_score=excluded.match_score,
                        source=excluded.source
                    """,
                    (
                        item.get("city", ""),
                        item.get("institution_name", ""),
                        item.get("category", "Hospital"),
                        item.get("website_url", ""),
                        item.get("career_page_url", ""),
                        item.get("job_title", ""),
                        item.get("job_url", ""),
                        item.get("hr_email", ""),
                        all_emails,
                        item.get("requirements", ""),
                        matched_titles,
                        float(item.get("match_score", 0.0)),
                        item.get("source", "direct_crawl"),
                        item.get("status", "New"),
                        now,
                    ),
                )
        return self.list_jobs(city=jobs[0]["city"] if jobs else None)

    def list_jobs(
        self,
        city: str | None = None,
        category: str | None = None,
    ) -> list[dict[str, Any]]:
        query = "SELECT * FROM jobs WHERE 1=1"
        params: list[Any] = []
        if city:
            query += " AND lower(city) = lower(?)"
            params.append(city.strip())
        if category and category != "All":
            query += " AND category = ?"
            params.append(category)
        query += " ORDER BY match_score DESC, id DESC"
        with self._connect() as conn:
            rows = conn.execute(query, params).fetchall()
            sent_rows = conn.execute(
                "SELECT recipient_email_lower, last_sent_at, delivery_status, bounce_reason FROM sent_recipients"
            ).fetchall()
        sent_map = {r["recipient_email_lower"]: dict(r) for r in sent_rows}
        items: list[dict[str, Any]] = []
        for r in rows:
            d = self._row_to_dict(r)
            norm = normalize_email(d.get("hr_email"))
            sr = sent_map.get(norm) if norm else None
            d["email_already_sent"] = bool(sr)
            d["email_bounced"] = bool(sr and sr.get("delivery_status") == "Bounced")
            d["bounce_reason"] = (sr.get("bounce_reason") or "") if sr else ""
            if sr and not d.get("sent_at"):
                d["sent_at"] = sr["last_sent_at"]
            items.append(d)
        return items

    def get_job(self, job_id: int) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        return self._row_to_dict(row) if row else None

    def update_job_fields(self, job_id: int, **fields: Any) -> dict[str, Any] | None:
        allowed = {
            "hr_email",
            "requirements",
            "status",
            "proposal_subject",
            "proposal_body",
            "cover_letter",
            "sent_at",
            "job_title",
        }
        updates = {k: v for k, v in fields.items() if k in allowed}
        if not updates:
            return self.get_job(job_id)
        set_clause = ", ".join(f"{k} = ?" for k in updates)
        params = list(updates.values()) + [job_id]
        with self._connect() as conn:
            conn.execute(f"UPDATE jobs SET {set_clause} WHERE id = ?", params)
        return self.get_job(job_id)

    def delete_jobs_by_city(self, city: str) -> int:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM jobs WHERE lower(city) = lower(?)", (city.strip(),))
            return cur.rowcount

    def has_sent_to(self, recipient_email: str) -> dict[str, Any] | None:
        """Return saved sent-recipient record if this email was already contacted."""
        norm = normalize_email(recipient_email)
        if not norm:
            return None
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM sent_recipients WHERE recipient_email_lower = ?",
                (norm,),
            ).fetchone()
        return dict(row) if row else None

    def record_sent_recipient(
        self,
        recipient_email: str,
        institution_name: str = "",
        subject: str = "",
        job_id: int | None = None,
    ) -> dict[str, Any] | None:
        """Save or update a recipient email in the persistent duplicate-protection table."""
        clean = (recipient_email or "").strip()
        norm = normalize_email(clean)
        if not norm or "@" not in norm:
            return None
        now = _now_iso()
        with self._connect() as conn:
            inst = institution_name.strip()
            if not inst and job_id is not None:
                jrow = conn.execute("SELECT institution_name FROM jobs WHERE id = ?", (job_id,)).fetchone()
                if jrow:
                    inst = jrow["institution_name"] or ""
            conn.execute(
                """
                INSERT INTO sent_recipients (
                    recipient_email_lower, recipient_email, institution_name,
                    last_subject, last_job_id, send_count, first_sent_at, last_sent_at
                ) VALUES (?, ?, ?, ?, ?, 1, ?, ?)
                ON CONFLICT(recipient_email_lower) DO UPDATE SET
                    recipient_email=excluded.recipient_email,
                    institution_name=CASE WHEN excluded.institution_name != '' THEN excluded.institution_name ELSE sent_recipients.institution_name END,
                    last_subject=CASE WHEN excluded.last_subject != '' THEN excluded.last_subject ELSE sent_recipients.last_subject END,
                    last_job_id=COALESCE(excluded.last_job_id, sent_recipients.last_job_id),
                    send_count=sent_recipients.send_count + 1,
                    last_sent_at=excluded.last_sent_at
                """,
                (norm, clean, inst, subject.strip(), job_id, now, now),
            )
        return self.has_sent_to(norm)

    def list_sent_recipients(self, limit: int = 500) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM sent_recipients ORDER BY last_sent_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(r) for r in rows]

    def mark_recipient_bounced(self, recipient_email: str, bounce_reason: str = "") -> dict[str, Any] | None:
        """Mark an email address as Bounced so the app warns/blocks future sends and updates job status."""
        clean = (recipient_email or "").strip()
        norm = normalize_email(clean)
        if not norm or "@" not in norm:
            return None
        now = _now_iso()
        reason = (bounce_reason or "Delivery failed (bounced by recipient mail server).").strip()[:300]
        with self._connect() as conn:
            jrow = conn.execute(
                "SELECT id, institution_name FROM jobs WHERE lower(trim(hr_email)) = ? LIMIT 1",
                (norm,),
            ).fetchone()
            inst = jrow["institution_name"] if jrow else ""
            jid = jrow["id"] if jrow else None
            conn.execute(
                """
                INSERT INTO sent_recipients (
                    recipient_email_lower, recipient_email, institution_name,
                    last_subject, last_job_id, send_count, first_sent_at, last_sent_at,
                    delivery_status, bounce_reason
                ) VALUES (?, ?, ?, '', ?, 1, ?, ?, 'Bounced', ?)
                ON CONFLICT(recipient_email_lower) DO UPDATE SET
                    delivery_status='Bounced',
                    bounce_reason=excluded.bounce_reason
                """,
                (norm, clean, inst, jid, now, now, reason),
            )
            conn.execute(
                "UPDATE jobs SET status = 'Bounced' WHERE lower(trim(hr_email)) = ?",
                (norm,),
            )
        return self.has_sent_to(norm)

    def remove_sent_recipient(self, recipient_email: str) -> bool:
        norm = normalize_email(recipient_email)
        if not norm:
            return False
        with self._connect() as conn:
            cur = conn.execute(
                "DELETE FROM sent_recipients WHERE recipient_email_lower = ?",
                (norm,),
            )
            return cur.rowcount > 0

    def log_email(
        self,
        job_id: int | None,
        recipient_email: str,
        subject: str,
        attachment_name: str,
        status: str,
        error_message: str = "",
        is_test: bool = False,
        institution_name: str = "",
    ) -> None:
        now = _now_iso()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO email_logs (
                    job_id, recipient_email, subject, attachment_name, status, error_message, sent_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (job_id, recipient_email, subject, attachment_name, status, error_message, now),
            )
            if job_id is not None:
                if status == "Sent":
                    conn.execute(
                        "UPDATE jobs SET status = 'Sent', sent_at = ? WHERE id = ?",
                        (now, job_id),
                    )
                else:
                    conn.execute(
                        "UPDATE jobs SET status = 'Failed' WHERE id = ?",
                        (job_id,),
                    )
        if status == "Sent" and not is_test:
            self.record_sent_recipient(
                recipient_email=recipient_email,
                institution_name=institution_name,
                subject=subject,
                job_id=job_id,
            )

    def list_email_logs(self, limit: int = 100) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM email_logs ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(r) for r in rows]

    @staticmethod
    def _row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        for json_col in ("all_emails", "matched_titles"):
            try:
                d[json_col] = json.loads(d.get(json_col) or "[]")
            except json.JSONDecodeError:
                d[json_col] = []
        return d
