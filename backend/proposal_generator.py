"""Tailored Job Proposal, Email Pitch & Cover Letter Generator based on Job Requirements."""

from __future__ import annotations

import re
from typing import Any

from backend.llm_client import LLMClient


def _extract_matching_highlights(cv_data: dict[str, Any], requirements: str, category: str) -> list[str]:
    """Select the strongest CV achievements relevant to the target job requirements & sector."""
    req_low = (requirements or "").lower()
    raw_low = (cv_data.get("raw_text") or "").lower()
    highlights: list[str] = []

    if cv_data.get("license_info"):
        highlights.append(f"Active professional licensure: {cv_data['license_info']}.")

    # Qualifications
    edu = cv_data.get("education") or []
    if edu:
        highlights.append(f"Academic credentials: {edu[0]}" + (f"; {edu[1]}." if len(edu) > 1 else "."))

    # Match specific subspecialties requested or relevant to the institution type
    subspecialty_checks = [
        (["haematology", "hematology", "blood film", "bone marrow", "hematopatholog"],
         "Extensive diagnostic expertise in Haematology, peripheral blood film examination, and bone marrow investigations."),
        (["chemistry", "hormon", "endocrin", "biochemistry"],
         "Hands-on oversight of Clinical Chemistry and Hormonal Assays, including result validation and clinical correlation."),
        (["immunology", "histocompatibility", "hla", "transplant"],
         "Specialized experience in Immunology, Histocompatibility (HLA) testing, and organ transplantation laboratory diagnostics."),
        (["flow cytometry", "immunophenotyp"],
         "Practical subspecialty experience in Flow Cytometry laboratory diagnostics and specialized cellular investigations."),
        (["blood bank", "transfusion"],
         "One year of dedicated practical experience in University Hospital Blood Bank and transfusion medicine services."),
        (["quality", "gahar", "cbahi", "cap", "iso", "accreditation"],
         "Proven contribution to laboratory quality management systems, continuous improvement, and GAHAR accreditation preparation."),
        (["teach", "university", "academic", "faculty", "lecturer", "professor", "education", "student"],
         "Over 7 years of academic teaching experience (Demonstrator, Assistant Lecturer, and Lecturer in Clinical Pathology) delivering undergraduate and postgraduate medical education."),
    ]

    for triggers, statement in subspecialty_checks:
        if any(t in raw_low for t in triggers):
            if any(t in req_low for t in triggers):
                highlights.append(statement)

    # Sector-specific defaults if few requirement tokens were scraped
    if len(highlights) < 4:
        if category == "University":
            highlights.append(
                "Current Lecturer in Clinical Pathology with combined university hospital diagnostic service and undergraduate/postgraduate teaching experience."
            )
            highlights.append(
                "Strong foundation in multidisciplinary clinical collaboration, practical laboratory instruction, and academic departmental leadership."
            )
        elif category in {"Medical Lab", "Pathology Lab"}:
            highlights.append(
                "Comprehensive multi-unit mastery across Clinical Chemistry, Hormonal Assays, Haematology, Immunology/HLA, Flow Cytometry, Parasitology, Urinalysis, and Blood Bank."
            )
            highlights.append(
                "Demonstrated laboratory quality improvement and GAHAR accreditation preparation aligned with international diagnostic standards."
            )
        else:
            highlights.append(
                "13+ years of university hospital Clinical Pathology experience covering Clinical Chemistry, Haematology, Immunology/Histocompatibility, Flow Cytometry, and Blood Bank."
            )
            highlights.append(
                "Experienced in laboratory result validation, multidisciplinary clinical consultation, and GAHAR quality accreditation readiness."
            )

    # Deduplicate preserving order
    unique: list[str] = []
    for h in highlights:
        if h not in unique:
            unique.append(h)
    return unique[:5]


def generate_job_proposal(
    cv_data: dict[str, Any],
    institution_name: str,
    job_title: str,
    category: str = "Hospital",
    job_requirements: str = "",
    tone: str = "Formal Medical Executive",
    llm: LLMClient | None = None,
) -> dict[str, Any]:
    """
    Generate a tailored Email Subject, Application Email Proposal, and Formal Cover Letter
    grounded in the candidate's CV and the target job's requirements.
    """
    clean_title = re.sub(r"^Direct Career Portal\s*[—\-:]\s*", "", job_title).strip() or "Senior Registrar in Clinical Pathology"
    candidate_name = cv_data.get("full_name", "Candidate")
    phone = cv_data.get("phone", "")
    email = cv_data.get("email", "")
    location = cv_data.get("location", "")
    years = cv_data.get("years_experience") or 13
    license_info = cv_data.get("license_info", "")

    highlights = _extract_matching_highlights(cv_data, job_requirements, category)
    bullet_block = "\n".join(f"• {h}" for h in highlights)

    if category == "University":
        salutation = f"Dear Faculty Recruitment Committee / Head of Pathology Department at {institution_name},"
        opening_angle = (
            f"I am writing to express my strong interest in the {clean_title} position at {institution_name}. "
            f"Holding a Doctorate (MD) in Clinical Pathology and currently serving as a Lecturer and Senior Registrar in Clinical Pathology "
            f"with over {years} years of university hospital and medical education experience, I am eager to contribute to both "
            f"academic excellence and clinical laboratory services at your esteemed institution."
        )
    elif category in {"Medical Lab", "Pathology Lab"}:
        salutation = f"Dear Medical Director / Human Resources Team at {institution_name},"
        opening_angle = (
            f"I am pleased to submit my application for the {clean_title} role at {institution_name}. "
            f"As an MD-qualified Clinical Pathologist"
            + (f" ({license_info})" if license_info else "")
            + f" with more than {years} years of multi-unit clinical laboratory medicine experience, I bring rigorous diagnostic oversight, "
            "result interpretation expertise, and proven accreditation-focused quality management."
        )
    else:
        salutation = f"Dear Medical Recruitment / Human Resources Team at {institution_name},"
        opening_angle = (
            f"I am writing to apply for the {clean_title} position at {institution_name}. "
            f"With over {years} years of experience in Clinical Pathology and university hospital laboratory medicine, "
            f"an MD in Clinical Pathology"
            + (f", and active {license_info}" if license_info else "")
            + ", I am well-positioned to immediately support your laboratory department and multidisciplinary patient-care teams."
        )

    req_snippet_note = ""
    if job_requirements and len(job_requirements.strip()) > 30 and not job_requirements.startswith("Official career section of"):
        req_snippet_note = (
            "\nHaving reviewed your department's requirements, my background aligns directly with your clinical, "
            "diagnostic, and quality assurance priorities:\n"
        )
    else:
        req_snippet_note = "\nKey qualifications and clinical strengths I bring to your team include:\n"

    subject = f"Application for {clean_title} – {candidate_name}"
    if "scfhs" in license_info.lower():
        subject += " (SCFHS Licensed)"

    contact_sig = " | ".join(p for p in [location, phone, email] if p)

    # Dynamically extract primary organization(s) from CV experience
    orgs = [
        exp.get("organization", "").strip()
        for exp in (cv_data.get("experience") or [])
        if exp.get("organization", "").strip()
    ]
    primary_org_phrase = orgs[0] if orgs else "my clinical and academic institutions"

    if tone == "Concise Direct Pitch":
        short_bullets = "\n".join(f"• {h}" for h in highlights[:3])
        email_body = (
            f"{salutation}\n\n"
            f"I am applying for the {clean_title} role at {institution_name}. "
            f"I bring {years}+ years in Clinical Pathology & Laboratory Medicine"
            + (f" ({license_info})" if license_info else "")
            + ", ready to contribute immediately.\n\n"
            f"Core Fit:\n{short_bullets}\n\n"
            f"My ATS-optimized CV is attached. I would appreciate the opportunity to speak briefly about how I can support {institution_name}.\n\n"
            f"Best regards,\n"
            f"{candidate_name}\n"
            f"{contact_sig}"
        )
    elif tone == "Academic Faculty":
        email_body = (
            f"{salutation}\n\n"
            f"I am pleased to submit my academic and clinical candidacy for the {clean_title} appointment at {institution_name}. "
            f"Combining an MD in Clinical Pathology, university faculty teaching experience, and over {years} years of "
            f"university hospital diagnostic laboratory practice, I am committed to advancing medical education, curriculum delivery, "
            f"and evidence-based diagnostic medicine.\n"
            f"{req_snippet_note}\n"
            f"{bullet_block}\n\n"
            f"Please find my attached Curriculum Vitae detailing my teaching record, clinical laboratory leadership, and licensure. "
            f"I would welcome the opportunity to discuss how I can contribute to your department's academic and clinical mission.\n\n"
            f"Respectfully,\n"
            f"{candidate_name}\n"
            f"{cv_data.get('headline', '')}\n"
            f"{contact_sig}"
        )
    else:
        email_body = (
            f"{salutation}\n\n"
            f"{opening_angle}\n"
            f"{req_snippet_note}\n"
            f"{bullet_block}\n\n"
            f"I have attached my updated ATS-optimized Curriculum Vitae for your review. I would welcome the opportunity to discuss "
            f"how my clinical pathology expertise, laboratory quality experience, and dedication to diagnostic excellence can add value to {institution_name}.\n\n"
            f"Thank you for your time and consideration.\n\n"
            f"Sincerely,\n"
            f"{candidate_name}\n"
            f"{cv_data.get('headline', '')}\n"
            f"{contact_sig}"
        )

    cover_letter = (
        f"{candidate_name}\n"
        f"{contact_sig}\n"
        f"{license_info}\n\n"
        f"To: Recruitment & Medical Affairs Department\n"
        f"Institution: {institution_name}\n"
        f"Position: {clean_title}\n\n"
        f"{salutation}\n\n"
        f"{opening_angle}\n\n"
        f"Throughout my clinical and academic career at {primary_org_phrase}, "
        f"I have built deep practical competence across core laboratory disciplines, ensuring accurate diagnostic interpretation, "
        f"timely clinical consultation, and strict adherence to quality standards.\n"
        f"{req_snippet_note}\n"
        f"{bullet_block}\n\n"
        f"I am particularly drawn to {institution_name} for its commitment to clinical excellence and diagnostic quality. "
        f"Being based in {location or 'Saudi Arabia'} and ready to contribute immediately, I would be honored to meet with your team "
        f"to discuss how I can support your pathology and laboratory medicine objectives.\n\n"
        f"Thank you for considering my application. Please find my attached Curriculum Vitae for full details of my qualifications.\n\n"
        f"Yours faithfully,\n"
        f"{candidate_name}"
    )

    used_llm = False
    if llm and llm.is_configured:
        prompt = (
            "Write a tailored job application email and formal cover letter for this candidate applying directly "
            "to the institution below. Stay 100% faithful to the candidate's actual credentials (never fabricate experience).\n"
            "Return ONLY valid JSON with keys: subject, email_body, cover_letter.\n\n"
            f"Tone: {tone}\n"
            f"Institution: {institution_name} ({category})\n"
            f"Target Job Title: {clean_title}\n"
            f"Job Requirements: {job_requirements[:2000]}\n\n"
            f"Candidate CV:\n{cv_data.get('raw_text', '')[:3500]}"
        )
        llm_res = llm.complete_json(
            "You are a senior medical & academic career advisor crafting concise, high-conversion job applications.",
            prompt,
            temperature=0.35,
        )
        if isinstance(llm_res, dict) and llm_res.get("email_body"):
            subject = str(llm_res.get("subject") or subject).strip()
            email_body = str(llm_res["email_body"]).strip()
            cover_letter = str(llm_res.get("cover_letter") or cover_letter).strip()
            used_llm = True

    return {
        "subject": subject,
        "email_body": email_body,
        "cover_letter": cover_letter,
        "matched_highlights": highlights,
        "used_llm": used_llm,
    }
