"""CV Parser supporting PDF and DOCX files with structured medical/academic field extraction."""

from __future__ import annotations

import io
import re
from pathlib import Path
from typing import Any

from docx import Document
from pypdf import PdfReader


SECTION_HEADERS = {
    "PROFESSIONAL PROFILE": "summary",
    "PROFILE": "summary",
    "SUMMARY": "summary",
    "OBJECTIVE": "summary",
    "CORE COMPETENCIES": "competencies",
    "SKILLS": "competencies",
    "KEY SKILLS": "competencies",
    "PROFESSIONAL EXPERIENCE": "experience",
    "WORK EXPERIENCE": "experience",
    "EXPERIENCE": "experience",
    "EMPLOYMENT HISTORY": "experience",
    "CLINICAL LABORATORY EXPERIENCE": "lab_experience",
    "LABORATORY EXPERIENCE": "lab_experience",
    "CLINICAL EXPERIENCE": "lab_experience",
    "EDUCATION AND ACADEMIC QUALIFICATIONS": "education",
    "EDUCATION": "education",
    "ACADEMIC QUALIFICATIONS": "education",
    "PROFESSIONAL REGISTRATION AND LICENSURE": "registrations",
    "LICENSURE": "registrations",
    "CERTIFICATIONS AND LICENSES": "registrations",
    "REGISTRATIONS": "registrations",
    "PROFESSIONAL INTERESTS": "interests",
    "INTERESTS": "interests",
    "ADDITIONAL INFORMATION": "additional_info",
}


def extract_text_from_pdf_bytes(data: bytes) -> tuple[str, int]:
    reader = PdfReader(io.BytesIO(data))
    pages = []
    for page in reader.pages:
        pages.append(page.extract_text() or "")
    return "\n".join(pages), len(reader.pages)


def extract_text_from_docx_bytes(data: bytes) -> tuple[str, int]:
    doc = Document(io.BytesIO(data))
    lines = [p.text for p in doc.paragraphs if p.text.strip()]
    for table in doc.tables:
        for row in table.rows:
            row_text = " | ".join(cell.text.strip() for cell in row.cells if cell.text.strip())
            if row_text:
                lines.append(row_text)
    return "\n".join(lines), max(1, len(lines) // 45 + 1)


def _clean_line(line: str) -> str:
    line = line.replace("\uf0b7", "•").replace("\u2022", "•").replace("\xa0", " ")
    return re.sub(r"\s+", " ", line).strip()


def _is_footer_line(line: str, name_hint: str) -> bool:
    if "|" in line and name_hint and name_hint.lower().split()[0] in line.lower():
        if len(line) < 95 and "senior registrar" in line.lower() and not line.isupper():
            return True
    return False


def parse_cv_bytes(data: bytes, filename: str) -> dict[str, Any]:
    lower = filename.lower()
    if lower.endswith(".pdf"):
        raw_text, page_count = extract_text_from_pdf_bytes(data)
    elif lower.endswith(".docx"):
        raw_text, page_count = extract_text_from_docx_bytes(data)
    else:
        raw_text = data.decode("utf-8", errors="ignore")
        page_count = 1
    return parse_cv_text(raw_text, filename=filename, page_count=page_count)


def parse_cv_file(path: Path) -> dict[str, Any]:
    return parse_cv_bytes(path.read_bytes(), path.name)


def parse_cv_text(
    raw_text: str,
    filename: str = "cv.pdf",
    page_count: int = 1,
) -> dict[str, Any]:
    raw_lines = [_clean_line(l) for l in raw_text.splitlines()]
    lines = [l for l in raw_lines if l]

    # Identify top header lines before the first recognized section
    header_lines: list[str] = []
    sections: dict[str, list[str]] = {}
    current_section: str | None = None

    # First pass to guess name for footer filtering
    name_guess = ""
    for l in lines[:5]:
        if re.search(r"@|\+?\d{7,}", l):
            continue
        if len(l) > 4:
            name_guess = l
            break

    for line in lines:
        if _is_footer_line(line, name_guess):
            continue
        upper = line.upper().strip(" :")
        if upper in SECTION_HEADERS:
            current_section = SECTION_HEADERS[upper]
            sections.setdefault(current_section, [])
            continue
        if current_section is None:
            header_lines.append(line)
        else:
            sections[current_section].append(line)

    # Extract key contact & identity fields
    full_name = header_lines[0] if header_lines else "Candidate"
    headline = header_lines[1] if len(header_lines) > 1 else ""

    email_match = re.search(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", raw_text)
    email = email_match.group(0) if email_match else ""

    phone_match = re.search(r"\+?\d[\d\s\-()]{7,18}\d", raw_text)
    phone = re.sub(r"\s+", " ", phone_match.group(0)).strip() if phone_match else ""

    license_match = re.search(
        r"(SCFHS[^\n]*|Saudi Commission for Health Specialties[^\n]*|Licence No\.?:?\s*\w+)",
        raw_text,
        flags=re.IGNORECASE,
    )
    license_info = license_match.group(0).strip() if license_match else ""

    # Extract location
    location = ""
    for hl in header_lines:
        if "|" in hl and any(
            loc_word in hl.lower()
            for loc_word in ["riyadh", "jeddah", "dammam", "saudi", "egypt", "dubai", "uae", "qatar", "kuwait", "cairo"]
        ):
            parts = [p.strip() for p in hl.split("|")]
            for p in parts:
                if "@" not in p and not re.search(r"\+?\d{6,}", p):
                    location = p
                    break
            if location:
                break
    if not location:
        loc_m = re.search(r"Location:\s*([^|\n]+)", raw_text, flags=re.IGNORECASE)
        if loc_m:
            location = loc_m.group(1).strip()

    years_match = re.search(r"(\d+\+?)\s*(?:years?|yrs?)\s+of\s+experience", raw_text, flags=re.IGNORECASE)
    if not years_match:
        years_match = re.search(r"more than\s+(\d+)\s+years", raw_text, flags=re.IGNORECASE)
    years_experience = int(re.sub(r"\D", "", years_match.group(1))) if years_match else 0

    summary = " ".join(sections.get("summary", [])).strip()

    competencies_raw = " ".join(sections.get("competencies", []))
    core_competencies = [
        c.strip(" •;-")
        for c in re.split(r"\||•|;|,", competencies_raw)
        if len(c.strip(" •;-")) > 2
    ]

    # Parse structured experience blocks
    experience = _parse_experience_section(sections.get("experience", []))
    lab_experience = _parse_lab_experience_section(sections.get("lab_experience", []))
    education = _parse_list_items(sections.get("education", []))
    registrations = _parse_list_items(sections.get("registrations", []))
    interests = [
        i.strip(" .;•")
        for i in re.split(r";|\||,", " ".join(sections.get("interests", [])))
        if len(i.strip(" .;•")) > 2
    ]
    additional_info = " | ".join(sections.get("additional_info", [])).strip()

    # Check page 3 / trailing sparse page issue
    last_page_lines = 0
    if page_count > 1:
        approx_tail = sections.get("additional_info", [])
        last_page_lines = len(approx_tail)

    return {
        "filename": filename,
        "page_count": page_count,
        "full_name": full_name,
        "headline": headline,
        "location": location,
        "phone": phone,
        "email": email,
        "license_info": license_info,
        "years_experience": years_experience,
        "summary": summary,
        "core_competencies": core_competencies,
        "experience": experience,
        "lab_experience": lab_experience,
        "education": education,
        "registrations": registrations,
        "interests": interests,
        "additional_info": additional_info,
        "last_page_sparse": page_count >= 3 and last_page_lines <= 4,
        "raw_text": raw_text,
    }


def _parse_list_items(lines: list[str]) -> list[str]:
    items: list[str] = []
    for line in lines:
        cleaned = line.lstrip("•-* ").strip()
        if not cleaned:
            continue
        if line.startswith(("•", "-", "*")) or not items:
            items.append(cleaned)
        elif re.match(r"^(Doctorate|Master|Bachelor|PhD|MD|MBBCh|MSc|BSc|Board|Fellowship|Diploma)", cleaned, re.I):
            items.append(cleaned)
        else:
            items[-1] = f"{items[-1]} {cleaned}"
    return items


def _parse_experience_section(lines: list[str]) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    date_pattern = re.compile(
        r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\s+\d{4}\s*[–\-—]\s*(?:Present|(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\s+\d{4})",
        re.IGNORECASE,
    )

    for line in lines:
        if line.startswith(("•", "-", "*")):
            bullet = line.lstrip("•-* ").strip()
            if current is None:
                current = {"title": "Experience", "dates": "", "organization": "", "bullets": []}
                entries.append(current)
            current["bullets"].append(bullet)
            continue

        if "|" in line and date_pattern.search(line):
            title_part, date_part = [p.strip() for p in line.split("|", 1)]
            # If the previous entry has no bullets and no organization yet, attach as dual title
            if current and not current["bullets"] and not current["organization"] and current["dates"] == date_part:
                current["title"] = f"{current['title']} & {title_part}"
            else:
                current = {
                    "title": title_part,
                    "dates": date_part,
                    "organization": "",
                    "bullets": [],
                }
                entries.append(current)
            continue

        if current is not None:
            if not current["bullets"] and not current["organization"]:
                current["organization"] = line
            elif current["bullets"]:
                # Continuation of wrapped bullet line
                current["bullets"][-1] = f"{current['bullets'][-1]} {line}"
            else:
                current["organization"] = f"{current['organization']} — {line}"
    return entries


def _parse_lab_experience_section(lines: list[str]) -> list[dict[str, Any]]:
    groups: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    for line in lines:
        if line.startswith(("•", "-", "*")):
            item = line.lstrip("•-* ").strip()
            if current is None:
                current = {"unit": "General Laboratory", "items": []}
                groups.append(current)
            current["items"].append(item)
        else:
            if current and current["items"] and len(line) > 55:
                current["items"][-1] = f"{current['items'][-1]} {line}"
            else:
                current = {"unit": line.strip(" :"), "items": []}
                groups.append(current)
    return groups
