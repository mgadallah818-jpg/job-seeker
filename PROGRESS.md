# Project Progress Checkpoint

**Last Updated:** 2026-12-16  
**Repository:** `https://github.com/mgadallah818-jpg/job-seeker.git` (`main` branch)  
**Workspace:** `/home/mahmoud/Desktop/job seeker`

---

## Completed Work

1. **CV Parsing & Candidate Profile (`backend/cv_parser.py`)**
   - Parsed `Dr_Naglaa_Moustafa_Senior_Registrar_CV_ATS1.pdf` (Dr. Naglaa Ahmed Abdelhai Moustafa, MD — Senior Registrar & Lecturer in Clinical Pathology, Riyadh, SCFHS Licence No. `26952090`, 13+ years experience).
   - Supports uploading any PDF or DOCX CV via the Streamlit sidebar or `POST /cv/parse`.

2. **All Possible Job Titles Generator (`backend/job_titles.py`)**
   - Dynamically generates **27 categorized job titles** across **Hospitals**, **Medical Labs**, **Pathology Labs**, and **Universities** (plus optional LLM expansion and custom user titles).

3. **Backend REST API & Direct Institutional Career Crawler (`backend/api.py`, `backend/career_scraper.py`, `backend/config.py`)**
   - Discovers Hospitals, Medical Labs, Pathology Labs, and Universities in any city via curated regional directories + live **OpenStreetMap Overpass API** + live **official-website search**.
   - Crawls **only official institutional websites & career sections** — strictly blocks LinkedIn, Indeed, Bayt, Glassdoor, GulfTalent, Naukri, Monster, and other recruitment platforms.
   - Extracts career links, open positions, job requirements, and HR/recruitment emails (including Cloudflare-obfuscated emails), persisting results in local SQLite (`data/job_seeker.db`).

4. **ATS-Friendly CV Enhancer (`backend/ats_enhancer.py`)**
   - Audits ATS readiness, fixes weak/passive verbs, enriches domain keywords without fabricating credentials, eliminates the orphan 3rd page (**ATS score 73 → 98/100**), and exports a clean **2-page PDF** and **DOCX**.

5. **Tailored Proposal & Cover Letter Generator (`backend/proposal_generator.py`)**
   - Generates job-requirement-matched Email Subjects, Application Proposals, and Formal Cover Letters (fixed Streamlit widget-state bug in Tab 3 and Tab 5 so clicking **Generate Tailored Proposal** immediately populates all fields).

6. **Gmail SMTP Mailer & Interactive Setup/Test Tab (`backend/mailer.py`, `app.py` Tab 6)**
   - Supports single and batch email applications with Original CV or ATS-Enhanced CV (PDF/DOCX) attached, plus delivery logging in SQLite.
   - Added **Tab 6 (`6️⃣ Gmail SMTP Setup & Test`)** with step-by-step Google App Password instructions, live credential checks, **Save to Local `.env` (gitignored)**, **Test SMTP Login**, and **Send Test Email + CV to Myself**.

---

## Where to Continue Next

1. **Start the App:**
   ```bash
   cd "/home/mahmoud/Desktop/job seeker"
   ./run.sh
   ```
   - Streamlit UI: `http://localhost:8501`
   - FastAPI Backend Docs: `http://127.0.0.1:8000/docs`
2. **Connect Gmail SMTP (Tab 6 / Sidebar):**
   - Enter your Gmail address + 16-character Google App Password (from `https://myaccount.google.com/apppasswords`).
   - Run **1. Test SMTP Login Only**, optionally click **2. Save SMTP to Local `.env`**, and run **3. Send Test Email + CV to Myself** to confirm delivery.
3. **Run City Search & Send Applications:**
   - **Tab 4:** Click **Enhance CV for ATS Now** to generate the 2-page ATS PDF attachment.
   - **Tab 2:** Search target city (e.g., `Riyadh, Saudi Arabia`, `Jeddah`, `Dammam`, etc.).
   - **Tab 3:** Review discovered institutions/jobs, click **✨ Generate Tailored Proposal**, verify/add HR email, and click **📨 Send CV & Proposal via Gmail SMTP** (or use **Batch Send**).

### Suggested Future Enhancements (When Ready)
- Add Playwright/headless-browser fallback for JavaScript-rendered hospital career portals (e.g., Workday/Taleo/SuccessFactors portals) to scrape deeper individual vacancies & HR emails.
- Add automated HR email discovery fallback (official institution contact/about/department pages).
- Add Arabic + English bilingual proposal toggle for Saudi/GCC government hospitals & universities.
