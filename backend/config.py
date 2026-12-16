"""Configuration, blocklists, and institutional seed directories for the Job Seeker backend."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any
from dotenv import dotenv_values, load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
ENV_PATH = BASE_DIR / ".env"
load_dotenv(ENV_PATH)

DATA_DIR = BASE_DIR / "data"
OUTPUTS_DIR = BASE_DIR / "outputs"
DATA_DIR.mkdir(parents=True, exist_ok=True)
OUTPUTS_DIR.mkdir(parents=True, exist_ok=True)

DB_PATH = DATA_DIR / "job_seeker.db"

DEFAULT_CV_FILENAME = "Dr naglaa moustafa.pdf"
DEFAULT_CV_PATH = BASE_DIR / DEFAULT_CV_FILENAME

BACKEND_API_URL = os.getenv("BACKEND_API_URL", "http://127.0.0.1:8000")

SMTP_HOST = os.getenv("SMTP_HOST", "smtp.gmail.com")
SMTP_PORT = int(os.getenv("SMTP_PORT", "587"))
SMTP_EMAIL = os.getenv("SMTP_EMAIL", "")
SMTP_APP_PASSWORD = os.getenv("SMTP_APP_PASSWORD", "")


def get_smtp_config() -> dict[str, Any]:
    """Read the latest SMTP configuration from local .env and environment variables."""
    file_vals = dotenv_values(ENV_PATH) if ENV_PATH.exists() else {}
    host = (file_vals.get("SMTP_HOST") or os.getenv("SMTP_HOST") or "smtp.gmail.com").strip()
    port_raw = (file_vals.get("SMTP_PORT") or os.getenv("SMTP_PORT") or "587").strip()
    try:
        port = int(port_raw)
    except ValueError:
        port = 587
    email = (file_vals.get("SMTP_EMAIL") or os.getenv("SMTP_EMAIL") or "").strip()
    password = (file_vals.get("SMTP_APP_PASSWORD") or os.getenv("SMTP_APP_PASSWORD") or "").replace(" ", "").strip()
    return {
        "smtp_host": host,
        "smtp_port": port,
        "smtp_email": email,
        "smtp_password": password,
    }

LLM_PROVIDER = os.getenv("LLM_PROVIDER", "").strip().lower()
LLM_API_KEY = os.getenv("LLM_API_KEY", "").strip()
LLM_MODEL = os.getenv("LLM_MODEL", "").strip()

# Recruitment platforms, aggregators, and non-employer sites to strictly EXCLUDE
RECRUITMENT_PLATFORM_DOMAINS: set[str] = {
    "linkedin.com",
    "indeed.com",
    "bayt.com",
    "glassdoor.com",
    "glassdoor.co.uk",
    "gulftalent.com",
    "naukrigulf.com",
    "naukri.com",
    "monster.com",
    "monstergulf.com",
    "founditgulf.com",
    "foundit.in",
    "ziprecruiter.com",
    "jooble.org",
    "talent.com",
    "simplyhired.com",
    "careerbuilder.com",
    "wuzzuf.net",
    "forasna.com",
    "tanqeeb.com",
    "akhtaboot.com",
    "jobzella.com",
    "laimoon.com",
    "grabjobs.co",
    "adzuna.com",
    "jobrapido.com",
    "careerjet.com",
    "careerjet.ae",
    "careerjet.com.sa",
    "reed.co.uk",
    "totaljobs.com",
    "snagajob.com",
    "dice.com",
    "flexjobs.com",
    "wellfound.com",
    "angel.co",
    "upwork.com",
    "freelancer.com",
    "fiverr.com",
    "toptal.com",
    "medjobs.com",
    "healthecareers.com",
    "practiceLink.com",
    "practicelink.com",
    "doccafe.com",
    "doximity.com",
    "higheredjobs.com",
    "academickeys.com",
    "timeshighereducation.com",
    "jobs.ac.uk",
    "chronicle.com",
    "academicpositions.com",
    "drjobapp.com",
    "jobssaudis.com",
    "ewdifh.com",
    "wadhefa.com",
    "jobzaty.com",
    "mihnati.com",
    "saudijobs.com",
    "arabjobs.com",
    "dubizzle.com",
    "olx.com",
    "opensooq.com",
    "haraj.com.sa",
    # Non-employer general platforms / directories / social media
    "facebook.com",
    "instagram.com",
    "twitter.com",
    "x.com",
    "tiktok.com",
    "youtube.com",
    "pinterest.com",
    "reddit.com",
    "wikipedia.org",
    "wikimedia.org",
    "yelp.com",
    "tripadvisor.com",
    "yellowpages.com",
    "vezeeta.com",
    "altibbi.com",
    "whatclinic.com",
    "medpages.info",
    "zoominfo.com",
    "dnb.com",
    "crunchbase.com",
    "bloomberg.com",
    "reuters.com",
    "google.com",
    "maps.google.com",
    "bing.com",
    "duckduckgo.com",
}

INSTITUTION_CATEGORIES = [
    "Hospital",
    "Medical Lab",
    "Pathology Lab",
    "University",
]

# Common career paths checked directly on an institution's official website
CAREER_PATH_CANDIDATES = [
    "/careers",
    "/career",
    "/jobs",
    "/vacancies",
    "/employment",
    "/recruitment",
    "/join-us",
    "/work-with-us",
    "/en/careers",
    "/en/jobs",
    "/en/employment",
    "/en/recruitment",
    "/en/about-us/careers",
    "/about-us/careers",
    "/about/careers",
    "/hr",
    "/careers/",
    "/faculty-jobs",
    "/academic-vacancies",
]

CAREER_LINK_KEYWORDS = [
    "career",
    "careers",
    "job",
    "jobs",
    "vacanc",
    "employ",
    "recruit",
    "join us",
    "join our team",
    "work with us",
    "opportunities",
    "open positions",
    "faculty positions",
    "academic jobs",
    "medical staff",
    "physician recruitment",
    "وظائف",
    "الوظائف",
    "التوظيف",
    "انضم إلينا",
    "الفرص الوظيفية",
]

# Curated verified official websites of major healthcare, lab, and academic institutions
# Supplemented by live OpenStreetMap Overpass + DuckDuckGo direct-website discovery for ANY city.
CURATED_CITY_INSTITUTIONS: dict[str, list[dict[str, str]]] = {
    "riyadh": [
        # Hospitals
        {
            "name": "King Faisal Specialist Hospital & Research Centre (KFSH&RC)",
            "category": "Hospital",
            "website": "https://www.kfshrc.edu.sa",
            "career_url": "https://www.kfshrc.edu.sa/en/careers",
        },
        {
            "name": "Ministry of National Guard Health Affairs (MNGHA / King Abdulaziz Medical City)",
            "category": "Hospital",
            "website": "https://www.mngha.med.sa",
            "career_url": "https://careers.ngha.med.sa",
        },
        {
            "name": "King Fahad Medical City (KFMC)",
            "category": "Hospital",
            "website": "https://www.kfmc.med.sa",
            "career_url": "https://www.kfmc.med.sa/EN/Careers",
        },
        {
            "name": "Prince Sultan Military Medical City (PSMMC)",
            "category": "Hospital",
            "website": "https://www.psmmc.med.sa",
            "career_url": "https://www.psmmc.med.sa/en/careers",
        },
        {
            "name": "Dr. Sulaiman Al Habib Medical Group",
            "category": "Hospital",
            "website": "https://hmg.com",
            "career_url": "https://careers.hmg.com",
        },
        {
            "name": "Dallah Hospital",
            "category": "Hospital",
            "website": "https://www.dallah-hospital.com",
            "career_url": "https://www.dallah-hospital.com/english/careers",
        },
        {
            "name": "Mouwasat Medical Services",
            "category": "Hospital",
            "website": "https://www.mouwasat.com",
            "career_url": "https://www.mouwasat.com/en/careers/",
        },
        {
            "name": "Al Hammadi Hospitals",
            "category": "Hospital",
            "website": "https://alhammadi.com",
            "career_url": "https://alhammadi.com/careers/",
        },
        {
            "name": "Kingdom Hospital & Consulting Clinics",
            "category": "Hospital",
            "website": "https://www.kingdomhospital.com",
            "career_url": "https://www.kingdomhospital.com/careers/",
        },
        {
            "name": "Saudi German Health - Riyadh",
            "category": "Hospital",
            "website": "https://saudigermanhealth.com",
            "career_url": "https://careers.saudigermanhealth.com",
        },
        {
            "name": "Specialized Medical Center (SMC) Hospital",
            "category": "Hospital",
            "website": "https://www.smc.com.sa",
            "career_url": "https://www.smc.com.sa/en/careers",
        },
        {
            "name": "National Medical Care (Care Medical / Riyadh Care Hospital)",
            "category": "Hospital",
            "website": "https://www.care.med.sa",
            "career_url": "https://www.care.med.sa/careers",
        },
        {
            "name": "Security Forces Hospital Program - Riyadh",
            "category": "Hospital",
            "website": "https://www.sfh.med.sa",
            "career_url": "https://www.sfh.med.sa/en/careers",
        },
        {
            "name": "King Saud Medical City (KSMC)",
            "category": "Hospital",
            "website": "https://www.ksmc.med.sa",
            "career_url": "https://www.ksmc.med.sa/en/careers",
        },
        # Medical Labs & Pathology Labs
        {
            "name": "Al Borg Diagnostics (Al Borg Medical Laboratories)",
            "category": "Medical Lab",
            "website": "https://alborgdx.com",
            "career_url": "https://alborgdx.com/ksa/careers/",
        },
        {
            "name": "Delta Medical Laboratories",
            "category": "Medical Lab",
            "website": "https://www.delta-medlab.com",
            "career_url": "https://www.delta-medlab.com/careers/",
        },
        {
            "name": "Tibyana Medical Laboratories (Al-Mokhtabar KSA)",
            "category": "Medical Lab",
            "website": "https://www.almokhtabar-ksa.com",
            "career_url": "https://www.almokhtabar-ksa.com/careers",
        },
        {
            "name": "Arabian Diagnostics Laboratory (ADL)",
            "category": "Pathology Lab",
            "website": "https://www.adl.com.sa",
            "career_url": "https://www.adl.com.sa/careers",
        },
        {
            "name": "Wateen Medical Laboratories",
            "category": "Medical Lab",
            "website": "https://wateenlab.com",
            "career_url": "https://wateenlab.com/careers/",
        },
        {
            "name": "Alemad / BioLab / Futurelab Medical Laboratories",
            "category": "Pathology Lab",
            "website": "https://futurelab.com.sa",
            "career_url": "https://futurelab.com.sa/careers/",
        },
        {
            "name": "First Medical Laboratory (FML) / Al-Fariabi",
            "category": "Pathology Lab",
            "website": "https://www.fml-ksa.com",
            "career_url": "https://www.fml-ksa.com/careers",
        },
        {
            "name": "Saudi Medical Lab (SML)",
            "category": "Medical Lab",
            "website": "https://www.saudimedlab.com",
            "career_url": "https://www.saudimedlab.com/careers",
        },
        # Universities (Medical Colleges & University Hospitals)
        {
            "name": "King Saud University (KSU) & University Medical City (KKUH)",
            "category": "University",
            "website": "https://medicalcity.ksu.edu.sa",
            "career_url": "https://medicalcity.ksu.edu.sa/en/jobs",
        },
        {
            "name": "King Saud bin Abdulaziz University for Health Sciences (KSAU-HS)",
            "category": "University",
            "website": "https://www.ksau-hs.edu.sa",
            "career_url": "https://www.ksau-hs.edu.sa/English/Careers/Pages/default.aspx",
        },
        {
            "name": "Alfaisal University - College of Medicine",
            "category": "University",
            "website": "https://www.alfaisal.edu",
            "career_url": "https://www.alfaisal.edu/en/careers",
        },
        {
            "name": "Princess Nourah bint Abdulrahman University (PNU) & KAAUH",
            "category": "University",
            "website": "https://www.pnu.edu.sa",
            "career_url": "https://www.pnu.edu.sa/en/Deanship/HR/Pages/Home.aspx",
        },
        {
            "name": "Imam Mohammad Ibn Saud Islamic University (IMSIU) - College of Medicine",
            "category": "University",
            "website": "https://imamu.edu.sa",
            "career_url": "https://imamu.edu.sa/en/Pages/default.aspx",
        },
        {
            "name": "AlMaarefa University - College of Medicine",
            "category": "University",
            "website": "https://www.um.edu.sa",
            "career_url": "https://www.um.edu.sa/en/careers",
        },
        {
            "name": "Dar Al Uloom University - College of Medicine",
            "category": "University",
            "website": "https://dau.edu.sa",
            "career_url": "https://dau.edu.sa/en/careers/",
        },
    ],
    "jeddah": [
        {
            "name": "King Faisal Specialist Hospital & Research Centre - Jeddah",
            "category": "Hospital",
            "website": "https://www.kfshrc.edu.sa",
            "career_url": "https://www.kfshrc.edu.sa/en/careers",
        },
        {
            "name": "International Medical Center (IMC) Jeddah",
            "category": "Hospital",
            "website": "https://www.imc.med.sa",
            "career_url": "https://www.imc.med.sa/en/careers",
        },
        {
            "name": "Dr. Soliman Fakeeh Hospital (DSFH)",
            "category": "Hospital",
            "website": "https://www.fakeeh.care",
            "career_url": "https://careers.fakeeh.care",
        },
        {
            "name": "Saudi German Health - Jeddah",
            "category": "Hospital",
            "website": "https://saudigermanhealth.com",
            "career_url": "https://careers.saudigermanhealth.com",
        },
        {
            "name": "Al Borg Diagnostics - Jeddah",
            "category": "Medical Lab",
            "website": "https://alborgdx.com",
            "career_url": "https://alborgdx.com/ksa/careers/",
        },
        {
            "name": "King Abdulaziz University (KAU) & University Hospital",
            "category": "University",
            "website": "https://www.kau.edu.sa",
            "career_url": "https://www.kau.edu.sa/Home.aspx?lng=EN",
        },
        {
            "name": "Batterjee Medical College",
            "category": "University",
            "website": "https://www.bmc.edu.sa",
            "career_url": "https://www.bmc.edu.sa/en/careers",
        },
    ],
    "dammam": [
        {
            "name": "King Fahad Specialist Hospital Dammam (KFSH-D)",
            "category": "Hospital",
            "website": "https://www.kfsh.med.sa",
            "career_url": "https://www.kfsh.med.sa/en/careers",
        },
        {
            "name": "Mouwasat Hospital Dammam",
            "category": "Hospital",
            "website": "https://www.mouwasat.com",
            "career_url": "https://www.mouwasat.com/en/careers/",
        },
        {
            "name": "Johns Hopkins Aramco Healthcare (JHAH)",
            "category": "Hospital",
            "website": "https://www.jhah.com",
            "career_url": "https://www.jhah.com/en/careers",
        },
        {
            "name": "Almana Group of Hospitals",
            "category": "Hospital",
            "website": "https://www.almanahospital.com.sa",
            "career_url": "https://www.almanahospital.com.sa/careers",
        },
        {
            "name": "Imam Abdulrahman Bin Faisal University (IAU) & KFHU",
            "category": "University",
            "website": "https://www.iau.edu.sa",
            "career_url": "https://www.iau.edu.sa/en/careers",
        },
    ],
    "cairo": [
        {
            "name": "As-Salam International Hospital",
            "category": "Hospital",
            "website": "https://www.assih.com",
            "career_url": "https://www.assih.com/careers",
        },
        {
            "name": "Saudi German Hospital Cairo",
            "category": "Hospital",
            "website": "https://sghcairo.com",
            "career_url": "https://sghcairo.com/careers/",
        },
        {
            "name": "Cleopatra Hospitals Group",
            "category": "Hospital",
            "website": "https://www.cleopatrahospitals.com",
            "career_url": "https://www.cleopatrahospitals.com/careers/",
        },
        {
            "name": "Al Mokhtabar Labs (IDH)",
            "category": "Medical Lab",
            "website": "https://www.almokhtabar.com",
            "career_url": "https://www.almokhtabar.com/careers",
        },
        {
            "name": "Al Borg Laboratories Egypt (IDH)",
            "category": "Pathology Lab",
            "website": "https://www.alborglab.com",
            "career_url": "https://www.alborglab.com/careers",
        },
        {
            "name": "Cairo University - Kasr Al-Ainy Faculty of Medicine",
            "category": "University",
            "website": "https://medicine.cu.edu.eg",
            "career_url": "https://cu.edu.eg/Home",
        },
    ],
}
