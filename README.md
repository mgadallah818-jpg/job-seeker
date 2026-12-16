# Direct-Career Medical & Academic Job Seeker

A full-stack **FastAPI + Streamlit** job-seeking assistant designed to parse a candidate's CV, generate **all possible eligible job titles**, discover **Hospitals, Medical Labs, Pathology Labs, and Universities** in any target city, crawl **directly from their official career websites** (strictly excluding recruitment platforms like LinkedIn, Indeed, Bayt, Glassdoor, GulfTalent, etc.), **enhance the CV to be ATS-friendly (2-page PDF & DOCX)**, **generate tailored job proposals based on job requirements**, and **send applications with CV attachments directly via Gmail SMTP**.

---

## Key Features

1. **Intelligent CV Understanding (`backend/cv_parser.py`)**
   - Pre-configured to load the candidate CV PDF in the workspace (and supports uploading any PDF or DOCX CV).
   - Extracts personal details, licensure (e.g., SCFHS Registration/Licence No.), clinical subspecialties, academic appointments, education, and detects formatting issues such as sparse trailing pages.

2. **All Possible Job Title Generation (`backend/job_titles.py`)**
   - Automatically maps clinical, laboratory subspecialty, quality/accreditation, and academic teaching credentials into comprehensive job titles across:
     - **Hospitals** (e.g., *Senior Registrar in Clinical Pathology*, *Clinical Pathologist*, *Laboratory Medicine Physician*, *Blood Bank & Transfusion Medicine Physician*, *Transplant Immunology / HLA Lab Specialist*)
     - **Medical Labs** (e.g., *Medical Laboratory Director*, *Clinical Chemistry & Endocrinology Lab Specialist*, *Lab Quality Assurance Specialist*)
     - **Pathology Labs** (e.g., *Head of Clinical Pathology / Diagnostic Laboratory*, *Hematopathology Lab Physician*, *Flow Cytometry Specialist*)
     - **Universities** (e.g., *Assistant Professor of Clinical Pathology*, *Lecturer in Clinical Pathology*, *Faculty Member – Pathology & Lab Medicine*)

3. **Direct Institutional Career Crawler (`backend/career_scraper.py` + `backend/api.py`)**
   - Combines **verified regional healthcare/academic directories**, **OpenStreetMap Overpass API**, and **live official-website discovery** for any city worldwide.
   - Crawls **only official institutional career pages** (`/careers`, `/jobs`, `/employment`, `/vacancies`, etc.) and **strictly blocks recruitment platforms and aggregators**.
   - Extracts matching job listings, direct career URLs, job requirements, and official HR/recruitment email addresses, storing all findings in SQLite (`data/job_seeker.db`).

4. **ATS-Friendly CV Enhancer (`backend/ats_enhancer.py`)**
   - Computes an ATS Readiness Score (0–100) before and after optimization.
   - Upgrades passive phrasing into clinical/academic action verbs, enriches factually aligned ATS keywords, and exports a clean, single-column, machine-readable **2-page PDF** and **DOCX** (eliminating orphan pages).

5. **Requirement-Based Proposal & Cover Letter Generator (`backend/proposal_generator.py`)**
   - Generates tailored Email Subjects, Application Proposals, and Formal Cover Letters aligned to the institution type (Hospital / Medical Lab / Pathology Lab / University) and specific job requirements.
   - Works out of the box with a built-in domain-expert engine and optionally supports **Gemini, OpenAI, OpenRouter, or Groq** APIs.

6. **Found Jobs Table & Gmail SMTP Application Sender (`backend/mailer.py` + `app.py`)**
   - Filterable table of discovered jobs & portals with match scores, direct career links, and HR emails.
   - Send single or batch applications with either the **Original CV** or **ATS-Enhanced CV (PDF/DOCX)** directly via your **Gmail App Password SMTP**, with full delivery status logging.

---

## Project Structure

```text
.
├── app.py                        # Streamlit frontend (5 tabs)
├── run.sh                        # Launch FastAPI backend + Streamlit app together
├── requirements.txt              # Python dependencies
├── .env.example                  # Environment template (Gmail SMTP & optional LLM)
└── backend/
    ├── api.py                    # FastAPI REST backend
    ├── config.py                 # Settings, recruitment platform blocklist, curated directories
    ├── cv_parser.py              # PDF/DOCX CV parser
    ├── job_titles.py             # Comprehensive multi-sector job title generator
    ├── career_scraper.py         # City discovery & direct career-page crawler
    ├── ats_enhancer.py           # ATS scorer, enhancer, 2-page PDF & DOCX exporter
    ├── proposal_generator.py     # Job-requirement-aware proposal & cover letter generator
    ├── mailer.py                 # Gmail SMTP client with attachment support
    ├── llm_client.py             # Optional Gemini/OpenAI/OpenRouter/Groq REST client
    └── database.py               # SQLite storage for jobs & sent email logs
```

---

## Quick Start

### 1. Install Dependencies
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

### 2. Configure Gmail SMTP (Optional via `.env` or directly in Streamlit sidebar)
Copy `.env.example` to `.env` and fill in your Gmail address and **16-character Google App Password** (never commit `.env` to Git):
```bash
cp .env.example .env
```
> **How to get a Gmail App Password:** Enable 2-Step Verification on your Google Account, then visit [Google App Passwords](https://myaccount.google.com/apppasswords), create an app password named `Job Seeker`, and paste the 16-character code into the sidebar or `.env`.

### 3. Run Backend API + Streamlit App
```bash
chmod +x run.sh
./run.sh
```
- **FastAPI Backend Docs (Swagger UI):** `http://127.0.0.1:8000/docs`
- **Streamlit Web App:** `http://localhost:8501`

---

## Backend REST API Endpoints

| Method | Endpoint | Description |
|---|---|---|
| `GET` | `/health` | Check backend health and default CV availability |
| `GET` | `/cv/default` | Parse default CV, ATS audit, and generated job titles |
| `POST` | `/cv/parse` | Upload and parse any PDF/DOCX CV |
| `POST` | `/cv/job-titles` | Generate all eligible job titles for a parsed CV |
| `POST` | `/cv/enhance-ats` | Enhance CV for ATS and export 2-page PDF + DOCX |
| `POST` | `/jobs/search` | Discover institutions in a city & crawl official career pages |
| `GET` | `/jobs` | List stored jobs/portals from SQLite |
| `PATCH` | `/jobs/{job_id}` | Update HR email, requirements, or status |
| `POST` | `/proposals/generate` | Generate tailored email proposal & formal cover letter |
| `POST` | `/email/test` | Verify Gmail SMTP credentials |
| `POST` | `/email/send` | Send job proposal + CV attachment via Gmail SMTP |
| `GET` | `/email/logs` | View application send history |
