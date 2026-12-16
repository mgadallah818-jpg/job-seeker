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
    "PROFESSIONAL SUMMARY": "summary",
    "EXECUTIVE SUMMARY": "summary",
    "PROFILE": "summary",
    "SUMMARY": "summary",
    "OBJECTIVE": "summary",
    "CORE COMPETENCIES": "competencies",
    "CLINICAL EXPERTISE": "clinical_expertise",
    "AREAS OF EXPERTISE": "clinical_expertise",
    "EXPERTISE": "clinical_expertise",
    "SKILLS": "competencies",
    "KEY SKILLS": "competencies",
    "PROFESSIONAL EXPERIENCE": "experience",
    "PROFESSIONAL EXPERIENCE (CONTINUED)": "experience",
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
    "PROFESSIONAL REGISTRATION AND LICENCES": "registrations",
    "PROFESSIONAL REGISTRATION AND LICENSES": "registrations",
    "LICENSURE": "registrations",
    "LICENCES": "registrations",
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
    for bullet_ch in ("\uf0b7", "\uf0a7", "\u2022", "\u25cf", "\u25aa", "\u25e6", "\x7f"):
        line = line.replace(bullet_ch, "•")
    line = line.replace("\xa0", " ")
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
    raw_split = raw_text.splitlines()
    # Keep track of whether each line was originally indented (e.g., pypdf bullet lines like "  Performed...")
    tagged_lines: list[tuple[str, bool]] = []
    for rl in raw_split:
        is_indented = bool(re.match(r"^\s{2,}\S", rl))
        cleaned = _clean_line(rl)
        if cleaned:
            tagged_lines.append((cleaned, is_indented))
    lines = [l for l, _ in tagged_lines]

    # Identify top header lines before the first recognized section
    header_lines: list[str] = []
    sections: dict[str, list[tuple[str, bool]]] = {}
    current_section: str | None = None

    # First pass to guess name for footer / running-header filtering
    name_guess = ""
    for l in lines[:5]:
        if re.search(r"@|\+?\d{7,}", l):
            continue
        if len(l) > 4:
            name_guess = l
            break

    for line, is_indented in tagged_lines:
        if _is_footer_line(line, name_guess):
            continue
        # Skip repeated running page header containing only the candidate's name
        if current_section is not None and name_guess and line.strip().lower() == name_guess.strip().lower():
            continue
        upper = line.upper().strip(" :")
        if upper in SECTION_HEADERS:
            current_section = SECTION_HEADERS[upper]
            sections.setdefault(current_section, [])
            continue
        if current_section is None:
            header_lines.append(line)
        else:
            sections[current_section].append((line, is_indented))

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

    years_match = re.search(
        r"(\d+\+?)\s*(?:years?|yrs?)\s+(?:of\s+experience|in\s+[A-Za-z]+)",
        raw_text,
        flags=re.IGNORECASE,
    )
    if not years_match:
        years_match = re.search(r"more than\s+(\d+)\s+years", raw_text, flags=re.IGNORECASE)
    years_experience = int(re.sub(r"\D", "", years_match.group(1))) if years_match else 0

    def _sec_texts(name: str) -> list[str]:
        return [t for t, _ in sections.get(name, [])]

    summary = " ".join(_sec_texts("summary")).strip()

    competencies_raw = " ".join(_sec_texts("competencies"))
    core_competencies = [
        c.strip(" •;-")
        for c in re.split(r"\||•|;|,", competencies_raw)
        if len(c.strip(" •;-")) > 2
    ]

    # Parse structured experience blocks
    experience = _parse_experience_section(sections.get("experience", []))
    lab_experience = _parse_lab_experience_section(_sec_texts("lab_experience"))

    # Parse CLINICAL EXPERTISE lines (e.g., "Immunology: Histocompatibility testing, ... and flow cytometry.")
    expertise_lines = _sec_texts("clinical_expertise")
    if expertise_lines:
        for eline in expertise_lines:
            if ":" in eline:
                unit, items_str = eline.split(":", 1)
                unit = unit.strip()
                parts = [
                    p.strip(" .;")
                    for p in re.split(r",|;|\band\b", items_str)
                    if len(p.strip(" .;")) > 2
                ]
                lab_experience.append({"unit": unit, "items": [items_str.strip()]})
                if unit and unit not in core_competencies:
                    core_competencies.append(unit)
                for p in parts:
                    p_cap = p[0].upper() + p[1:] if p else p
                    if p_cap.lower() not in {c.lower() for c in core_competencies}:
                        core_competencies.append(p_cap)
            else:
                if lab_experience:
                    lab_experience[-1]["items"][-1] = f"{lab_experience[-1]['items'][-1]} {eline}"

    education = _parse_list_items(_sec_texts("education"))
    registrations = _parse_registrations(_sec_texts("registrations"))
    interests = [
        i.strip(" .;•")
        for i in re.split(r";|\||,", " ".join(_sec_texts("interests")))
        if len(i.strip(" .;•")) > 2
    ]
    additional_info = " | ".join(_sec_texts("additional_info")).strip()

    # Check page 3 / trailing sparse page issue
    last_page_lines = 0
    if page_count > 1:
        approx_tail = _sec_texts("additional_info")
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


def _parse_registrations(lines: list[str]) -> list[str]:
    items: list[str] = []
    for line in lines:
        cleaned = line.lstrip("•-* ").strip()
        if not cleaned:
            continue
        if line.startswith(("•", "-", "*")) or not items:
            items.append(cleaned)
        elif ":" in cleaned[:25] or re.match(r"^(Saudi|Egypt|Registered|Licensed|SCFHS|Board|Syndicate)", cleaned, re.I):
            items.append(cleaned)
        else:
            items[-1] = f"{items[-1]} {cleaned}"
    return items


def _parse_experience_section(lines: list[tuple[str, bool]]) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    date_pattern = re.compile(
        r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\s+\d{4}\s*[–\-—]\s*(?:Present|(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\s+\d{4})",
        re.IGNORECASE,
    )

    for line, is_indented in lines:
        if line.startswith(("•", "-", "*")) or is_indented:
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
