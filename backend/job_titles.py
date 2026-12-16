"""Comprehensive Job Title Generator based on parsed CV content."""

from __future__ import annotations

from typing import Any

from backend.llm_client import LLMClient


def generate_job_titles(
    cv_data: dict[str, Any],
    llm: LLMClient | None = None,
) -> list[dict[str, Any]]:
    """
    Generate all relevant job titles for the CV owner across Hospitals,
    Medical Labs, Pathology Labs, Universities, and Leadership/Quality roles.
    """
    raw = (cv_data.get("raw_text") or "").lower()
    headline = (cv_data.get("headline") or "").lower()
    combined = f"{headline}\n{raw}"

    titles: list[dict[str, Any]] = []
    seen: set[str] = set()

    def add_title(
        title: str,
        sector: str,
        seniority: str,
        reason: str,
        keywords: list[str],
    ) -> None:
        key = title.strip().lower()
        if key not in seen:
            seen.add(key)
            titles.append(
                {
                    "title": title.strip(),
                    "sector": sector,
                    "seniority": seniority,
                    "match_reason": reason,
                    "search_keywords": keywords,
                }
            )

    # Core Clinical Pathology / Laboratory Medicine titles
    is_clin_path = any(
        k in combined
        for k in ["clinical pathology", "laboratory medicine", "clinical laboratory", "patholog"]
    )
    has_md_or_phd = any(k in combined for k in ["doctorate", "md", "phd", "ph.d"])
    has_scfhs = "scfhs" in combined or "saudi commission" in combined
    is_senior_registrar = "senior registrar" in combined or has_md_or_phd
    has_teaching = any(
        k in combined for k in ["lecturer", "assistant lecturer", "teaching", "faculty of medicine", "undergraduate", "postgraduate"]
    )
    has_haematology = any(k in combined for k in ["haematology", "hematology", "blood film", "bone marrow"])
    has_chemistry = any(k in combined for k in ["clinical chemistry", "hormonal", "biochemistry", "endocrin"])
    has_immunology_hla = any(
        k in combined for k in ["immunology", "histocompatibility", "transplantation", "hla"]
    )
    has_flow_cytometry = "flow cytometry" in combined
    has_blood_bank = any(k in combined for k in ["blood bank", "transfusion"])
    has_parasitology = any(k in combined for k in ["parasitology", "urinalysis", "stool"])
    has_quality = any(k in combined for k in ["quality", "gahar", "accreditation", "cbahi", "cap", "iso 15189"])

    if is_clin_path:
        if is_senior_registrar:
            add_title(
                "Senior Registrar in Clinical Pathology",
                "Hospital",
                "Senior Registrar",
                "Direct match to MD in Clinical Pathology" + (" and active SCFHS licensure" if has_scfhs else ""),
                ["senior registrar", "clinical pathology", "pathology", "laboratory medicine"],
            )
            add_title(
                "Clinical Pathology Specialist",
                "Hospital",
                "Specialist / Senior Registrar",
                "Matches full-scope clinical laboratory diagnostics and result sign-out experience",
                ["clinical pathology specialist", "clinical pathologist", "specialist pathology"],
            )
            add_title(
                "Clinical Pathologist",
                "Hospital",
                "Senior Physician",
                "Core physician role overseeing hospital diagnostic laboratory units",
                ["clinical pathologist", "pathologist", "laboratory physician"],
            )
            add_title(
                "Laboratory Medicine Physician",
                "Hospital",
                "Senior Registrar / Specialist",
                "International / tertiary-hospital equivalent title for Clinical Pathology physicians",
                ["laboratory medicine", "lab physician", "pathology"],
            )
            add_title(
                "Registrar in Clinical Pathology",
                "Hospital",
                "Registrar",
                "Broad eligibility for hospital pathology departments recruiting registrars",
                ["registrar", "clinical pathology", "pathology registrar"],
            )
            add_title(
                "Acting Consultant / Associate Consultant in Clinical Pathology",
                "Hospital",
                "Senior / Associate Consultant",
                "MD + 13+ years experience qualifies for Associate/Acting Consultant tracks in KSA/GCC hospitals",
                ["associate consultant", "consultant clinical pathology", "pathology consultant"],
            )

        # Medical Lab & Pathology Lab titles
        add_title(
            "Medical Laboratory Director",
            "Medical Lab",
            "Leadership / Director",
            "MD Clinical Pathologist authorized to direct reference and hospital diagnostic laboratories",
            ["laboratory director", "medical director lab", "lab director", "pathology director"],
        )
        add_title(
            "Head of Clinical Pathology / Diagnostic Laboratory",
            "Pathology Lab",
            "Department Head",
            "Over 13 years of multi-unit university hospital lab experience and quality leadership",
            ["head of laboratory", "head of pathology", "laboratory head"],
        )
        add_title(
            "Reference Laboratory Clinical Pathologist",
            "Pathology Lab",
            "Senior Specialist",
            "Matches private/reference diagnostic lab result review, validation, and clinical consultation",
            ["reference lab", "diagnostic pathologist", "clinical pathologist"],
        )
        add_title(
            "Diagnostic Laboratory Physician & Result Reviewer",
            "Medical Lab",
            "Senior Specialist",
            "Direct alignment with laboratory investigation review, interpretation, and multidisciplinary consults",
            ["laboratory physician", "diagnostic laboratory", "lab specialist"],
        )
        add_title(
            "Clinical Pathology & Laboratory Consultant (Private Labs)",
            "Pathology Lab",
            "Senior Specialist / Consultant",
            "Fits major medical laboratory chains (Al Borg, Delta, Tibyana, ADL) seeking licensed MD pathologists",
            ["pathology consultant", "medical lab physician", "clinical pathology"],
        )

    if has_haematology:
        add_title(
            "Clinical Haematology Laboratory Specialist / Senior Registrar",
            "Hospital",
            "Senior Registrar / Specialist",
            "Hands-on experience in haematology investigations, peripheral blood films, and bone marrow work",
            ["haematology", "hematology", "hematopathology", "blood film", "bone marrow"],
        )
        add_title(
            "Hematopathology Laboratory Physician",
            "Pathology Lab",
            "Specialist / Senior Registrar",
            "Aligns with peripheral blood film examination, bone marrow diagnostics, and flow cytometry",
            ["hematopathologist", "hematopathology", "haematology lab"],
        )

    if has_chemistry:
        add_title(
            "Clinical Chemistry & Endocrinology Laboratory Specialist",
            "Medical Lab",
            "Senior Specialist",
            "Extensive experience across Clinical Chemistry and Hormonal Assays",
            ["clinical chemistry", "biochemistry", "hormonal assays", "endocrinology lab"],
        )
        add_title(
            "Section Head – Clinical Chemistry & Hormonal Assays",
            "Hospital",
            "Section Head",
            "Qualified to supervise automated clinical chemistry and immunoassay sections",
            ["section head", "clinical chemistry", "chemistry laboratory"],
        )

    if has_immunology_hla:
        add_title(
            "Immunology & Histocompatibility (HLA) Laboratory Specialist",
            "Hospital",
            "Subspecialty Specialist",
            "Specialized immunology, histocompatibility testing, and organ transplantation lab experience",
            ["immunology", "histocompatibility", "hla", "transplant immunology"],
        )
        add_title(
            "Transplant Immunology Laboratory Physician",
            "Hospital",
            "Senior Registrar / Specialist",
            "High-demand tertiary hospital role (e.g., KFSH&RC, NGHA, KFMC organ transplant centers)",
            ["transplant", "histocompatibility", "hla", "immunogenetics"],
        )

    if has_flow_cytometry:
        add_title(
            "Flow Cytometry Laboratory Specialist / Physician",
            "Pathology Lab",
            "Subspecialty Specialist",
            "Practical experience within Flow Cytometry Unit and specialized immunophenotyping investigations",
            ["flow cytometry", "immunophenotyping", "hematopathology"],
        )

    if has_blood_bank:
        add_title(
            "Blood Bank & Transfusion Medicine Physician / Senior Registrar",
            "Hospital",
            "Senior Registrar / Specialist",
            "Practical experience in university hospital Blood Bank services and immunohematology",
            ["blood bank", "transfusion medicine", "immunohematology"],
        )

    if has_parasitology:
        add_title(
            "Clinical Parasitology & Routine Microscopy Lab Specialist",
            "Medical Lab",
            "Specialist",
            "Experience in parasitological diagnosis, routine urinalysis, and stool microscopy",
            ["parasitology", "microbiology", "urinalysis", "clinical laboratory"],
        )

    if has_quality:
        add_title(
            "Laboratory Quality Manager / Accreditation Lead (GAHAR / CBAHI / CAP)",
            "Hospital",
            "Quality Lead / Manager",
            "Hands-on laboratory quality improvement and GAHAR accreditation preparation experience",
            ["laboratory quality", "quality manager", "accreditation", "cbahi", "cap", "iso 15189"],
        )
        add_title(
            "Medical Laboratory Quality Assurance Specialist",
            "Medical Lab",
            "Senior Specialist",
            "Bridges clinical pathology expertise with accreditation readiness and continuous quality improvement",
            ["quality assurance", "laboratory quality", "clinical governance"],
        )

    if has_teaching:
        add_title(
            "Assistant Professor of Clinical Pathology",
            "University",
            "Academic Faculty",
            "MD (Doctorate) in Clinical Pathology + Lecturer rank + 7+ years university teaching experience",
            ["assistant professor", "clinical pathology", "faculty", "college of medicine"],
        )
        add_title(
            "Lecturer in Clinical Pathology",
            "University",
            "Academic Faculty",
            "Current academic appointment as Lecturer in Clinical Pathology, Faculty of Medicine",
            ["lecturer", "clinical pathology", "academic", "medicine faculty"],
        )
        add_title(
            "Faculty Member – Department of Pathology & Laboratory Medicine",
            "University",
            "Academic Faculty",
            "Experienced in undergraduate & postgraduate medical teaching and practical lab instruction",
            ["faculty member", "pathology", "laboratory medicine", "medical college"],
        )
        add_title(
            "Medical Education Specialist (Clinical Pathology / Lab Medicine)",
            "University",
            "Academic / Clinical Educator",
            "Combines curriculum teaching, practical lab supervision, and university hospital practice",
            ["medical education", "clinical instructor", "pathology educator"],
        )
        add_title(
            "University Hospital Clinical Pathologist & Academic Supervisor",
            "University",
            "Dual Clinical-Academic",
            "Ideal fit for academic medical cities (KSU Medical City, KSAU-HS, PNU/KAAUH, Alfaisal)",
            ["university hospital", "academic pathologist", "clinical supervisor"],
        )

    # Generic fallback for non-pathology uploaded CVs
    if not titles:
        headline_clean = cv_data.get("headline") or "Specialist"
        add_title(
            headline_clean.title(),
            "Hospital",
            "Experienced",
            "Extracted directly from CV headline",
            [w for w in headline_clean.lower().split() if len(w) > 3],
        )
        for comp in (cv_data.get("core_competencies") or [])[:6]:
            add_title(
                f"{comp} Specialist",
                "Medical Lab",
                "Specialist",
                f"Derived from core competency: {comp}",
                [comp.lower()],
            )

    # Optional LLM expansion if configured
    if llm and llm.is_configured:
        prompt = (
            "Given the candidate CV below, suggest up to 6 ADDITIONAL realistic job titles "
            "(not already in the existing list) across Hospitals, Medical Labs, Pathology Labs, "
            "and Universities. Return ONLY a JSON list of objects with keys: "
            "title, sector (Hospital|Medical Lab|Pathology Lab|University), seniority, match_reason, search_keywords (list of strings).\n\n"
            f"Existing titles: {[t['title'] for t in titles]}\n\n"
            f"CV Summary: {cv_data.get('summary', '')}\n"
            f"Competencies: {', '.join(cv_data.get('core_competencies', []))}\n"
            f"Education: {'; '.join(cv_data.get('education', []))}"
        )
        extra = llm.complete_json(
            "You are a senior healthcare & academic recruitment advisor.",
            prompt,
        )
        if isinstance(extra, list):
            for item in extra[:6]:
                if isinstance(item, dict) and item.get("title"):
                    add_title(
                        str(item["title"]),
                        str(item.get("sector", "Hospital")),
                        str(item.get("seniority", "Senior")),
                        str(item.get("match_reason", "AI-identified adjacent role")),
                        [str(k) for k in (item.get("search_keywords") or [])],
                    )

    return titles
