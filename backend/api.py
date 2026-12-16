"""FastAPI Backend REST API for the Direct-Career Job Seeker Platform."""

from __future__ import annotations

import base64
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from backend.ats_enhancer import (
    analyze_ats_score,
    build_ats_docx_bytes,
    build_ats_pdf_bytes,
    enhance_cv_for_ats,
    save_ats_files,
)
from backend.career_scraper import search_direct_career_jobs
from backend.config import DEFAULT_CV_PATH, INSTITUTION_CATEGORIES
from backend.cv_parser import parse_cv_bytes, parse_cv_file
from backend.database import JobDatabase
from backend.job_titles import generate_job_titles
from backend.llm_client import LLMClient
from backend.mailer import GmailMailer, get_smtp_setup_guide, save_smtp_to_local_env
from backend.proposal_generator import generate_job_proposal

app = FastAPI(
    title="Direct-Career Medical & Academic Job Seeker API",
    description=(
        "Backend API for parsing CVs, generating all possible job titles, discovering "
        "Hospitals / Medical Labs / Pathology Labs / Universities in any city directly from "
        "their official career websites (excluding recruitment platforms), ATS CV enhancement, "
        "tailored proposal generation, and Gmail SMTP job application delivery."
    ),
    version="1.0.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

db = JobDatabase()


class LLMConfigModel(BaseModel):
    provider: str = ""
    api_key: str = ""
    model: str = ""


class JobTitlesRequest(BaseModel):
    cv_data: dict[str, Any]
    llm: LLMConfigModel | None = None


class ATSEnhanceRequest(BaseModel):
    cv_data: dict[str, Any]
    target_role: str = ""
    target_job_requirements: str = ""
    llm: LLMConfigModel | None = None


class SearchJobsRequest(BaseModel):
    city: str = Field(..., min_length=2)
    categories: list[str] = Field(default_factory=lambda: list(INSTITUTION_CATEGORIES))
    target_titles: list[str] = Field(default_factory=list)
    cv_keywords: list[str] = Field(default_factory=list)
    use_osm: bool = True
    use_web_search: bool = True
    max_institutions: int = 25


class ProposalRequest(BaseModel):
    cv_data: dict[str, Any]
    institution_name: str
    job_title: str
    category: str = "Hospital"
    job_requirements: str = ""
    tone: str = "Formal Medical Executive"
    job_id: int | None = None
    llm: LLMConfigModel | None = None


class SMTPTestRequest(BaseModel):
    smtp_email: str
    smtp_password: str
    smtp_host: str = "smtp.gmail.com"
    smtp_port: int = 587


class SendEmailRequest(BaseModel):
    smtp_email: str
    smtp_password: str
    smtp_host: str = "smtp.gmail.com"
    smtp_port: int = 587
    recipient_email: str
    subject: str
    body: str
    job_id: int | None = None
    reply_to: str | None = None
    cc_self: bool = False
    attachment_filename: str | None = None
    attachment_base64: str | None = None
    use_default_cv: bool = False


class JobUpdateRequest(BaseModel):
    hr_email: str | None = None
    requirements: str | None = None
    status: str | None = None
    proposal_subject: str | None = None
    proposal_body: str | None = None
    cover_letter: str | None = None


def _make_llm(cfg: LLMConfigModel | None) -> LLMClient | None:
    if not cfg or not cfg.provider or not cfg.api_key:
        return None
    return LLMClient(provider=cfg.provider, api_key=cfg.api_key, model=cfg.model)


@app.get("/health")
def health() -> dict[str, Any]:
    return {
        "status": "ok",
        "default_cv_available": DEFAULT_CV_PATH.exists(),
        "default_cv_name": DEFAULT_CV_PATH.name,
    }


@app.get("/cv/default")
def get_default_cv() -> dict[str, Any]:
    if not DEFAULT_CV_PATH.exists():
        raise HTTPException(status_code=404, detail="Default CV PDF not found in workspace.")
    cv = parse_cv_file(DEFAULT_CV_PATH)
    audit = analyze_ats_score(cv)
    titles = generate_job_titles(cv)
    return {"cv": cv, "ats_audit": audit, "job_titles": titles}


@app.post("/cv/parse")
async def upload_and_parse_cv(file: UploadFile = File(...)) -> dict[str, Any]:
    content = await file.read()
    if not content:
        raise HTTPException(status_code=400, detail="Uploaded file is empty.")
    cv = parse_cv_bytes(content, file.filename or "uploaded_cv.pdf")
    audit = analyze_ats_score(cv)
    titles = generate_job_titles(cv)
    return {"cv": cv, "ats_audit": audit, "job_titles": titles}


@app.post("/cv/job-titles")
def api_generate_job_titles(req: JobTitlesRequest) -> dict[str, Any]:
    titles = generate_job_titles(req.cv_data, llm=_make_llm(req.llm))
    return {"count": len(titles), "job_titles": titles}


@app.post("/cv/enhance-ats")
def api_enhance_cv_ats(req: ATSEnhanceRequest) -> dict[str, Any]:
    result = enhance_cv_for_ats(
        cv_data=req.cv_data,
        target_role=req.target_role,
        target_job_requirements=req.target_job_requirements,
        llm=_make_llm(req.llm),
    )
    pdf_bytes = build_ats_pdf_bytes(result["enhanced_cv"])
    docx_bytes = build_ats_docx_bytes(result["enhanced_cv"])
    saved = save_ats_files(
        result["enhanced_cv"],
        base_name=f"{result['enhanced_cv'].get('full_name', 'Candidate')}_ATS_CV",
    )
    return {
        "enhanced_cv": result["enhanced_cv"],
        "plain_text": result["plain_text"],
        "before_audit": result["before_audit"],
        "after_audit": result["after_audit"],
        "used_llm": result["used_llm"],
        "pdf_base64": base64.b64encode(pdf_bytes).decode("ascii"),
        "docx_base64": base64.b64encode(docx_bytes).decode("ascii"),
        "saved_pdf_path": str(saved["pdf"]),
        "saved_docx_path": str(saved["docx"]),
    }


@app.post("/jobs/search")
def api_search_jobs(req: SearchJobsRequest) -> dict[str, Any]:
    result = search_direct_career_jobs(
        city=req.city,
        categories=req.categories,
        target_titles=req.target_titles,
        cv_keywords=req.cv_keywords,
        use_osm=req.use_osm,
        use_web_search=req.use_web_search,
        max_institutions=req.max_institutions,
    )
    stored = db.upsert_jobs(result["jobs"])
    result["stored_jobs"] = stored
    return result


@app.get("/jobs")
def api_list_jobs(city: str | None = None, category: str | None = None) -> dict[str, Any]:
    jobs = db.list_jobs(city=city, category=category)
    return {"count": len(jobs), "jobs": jobs}


@app.patch("/jobs/{job_id}")
def api_update_job(job_id: int, req: JobUpdateRequest) -> dict[str, Any]:
    updated = db.update_job_fields(job_id, **req.model_dump(exclude_none=True))
    if not updated:
        raise HTTPException(status_code=404, detail="Job not found.")
    return {"job": updated}


@app.post("/proposals/generate")
def api_generate_proposal(req: ProposalRequest) -> dict[str, Any]:
    prop = generate_job_proposal(
        cv_data=req.cv_data,
        institution_name=req.institution_name,
        job_title=req.job_title,
        category=req.category,
        job_requirements=req.job_requirements,
        tone=req.tone,
        llm=_make_llm(req.llm),
    )
    if req.job_id is not None:
        db.update_job_fields(
            req.job_id,
            proposal_subject=prop["subject"],
            proposal_body=prop["email_body"],
            cover_letter=prop["cover_letter"],
            status="Proposal Ready",
        )
    return prop


@app.get("/email/smtp-guide")
def api_smtp_guide() -> dict[str, Any]:
    return get_smtp_setup_guide()


@app.post("/email/save-env")
def api_save_smtp_env(req: SMTPTestRequest) -> dict[str, Any]:
    return save_smtp_to_local_env(
        smtp_email=req.smtp_email,
        smtp_password=req.smtp_password,
        smtp_host=req.smtp_host,
        smtp_port=req.smtp_port,
    )


@app.post("/email/test")
def api_test_smtp(req: SMTPTestRequest) -> dict[str, Any]:
    mailer = GmailMailer(
        smtp_email=req.smtp_email,
        smtp_password=req.smtp_password,
        smtp_host=req.smtp_host,
        smtp_port=req.smtp_port,
    )
    return mailer.test_connection()


@app.post("/email/send")
def api_send_email(req: SendEmailRequest) -> dict[str, Any]:
    mailer = GmailMailer(
        smtp_email=req.smtp_email,
        smtp_password=req.smtp_password,
        smtp_host=req.smtp_host,
        smtp_port=req.smtp_port,
    )
    att_bytes: bytes | None = None
    att_name: str | None = req.attachment_filename
    att_path: Path | None = None

    if req.attachment_base64:
        att_bytes = base64.b64decode(req.attachment_base64)
    elif req.use_default_cv and DEFAULT_CV_PATH.exists():
        att_path = DEFAULT_CV_PATH
        att_name = DEFAULT_CV_PATH.name

    res = mailer.send_application(
        recipient_email=req.recipient_email,
        subject=req.subject,
        body=req.body,
        attachment_bytes=att_bytes,
        attachment_filename=att_name,
        attachment_path=att_path,
        reply_to=req.reply_to,
        cc_self=req.cc_self,
    )
    db.log_email(
        job_id=req.job_id,
        recipient_email=req.recipient_email,
        subject=req.subject,
        attachment_name=att_name or "",
        status="Sent" if res["ok"] else "Failed",
        error_message="" if res["ok"] else res["message"],
    )
    return res


@app.get("/email/logs")
def api_email_logs() -> dict[str, Any]:
    return {"logs": db.list_email_logs()}
