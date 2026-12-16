"""Deep Official-Website HR & Recruitment Email Finder (No Recruitment Platforms)."""

from __future__ import annotations

import concurrent.futures
import re
from typing import Any
from urllib.parse import urljoin

import httpx
from bs4 import BeautifulSoup

from backend.career_scraper import (
    HEADERS,
    LOW_PRIORITY_EMAIL_TOKENS,
    _extract_emails_from_text,
    _same_organization_domain,
    extract_root_domain,
    is_recruitment_platform,
)
from backend.database import JobDatabase
from backend.email_verifier import classify_email_role, verify_email_address

try:
    from ddgs import DDGS
except Exception:
    DDGS = None

DEEP_CONTACT_PATHS = [
    "/contact",
    "/contact-us",
    "/contactus",
    "/en/contact",
    "/en/contact-us",
    "/en/contactus",
    "/careers",
    "/en/careers",
    "/recruitment",
    "/en/recruitment",
    "/hr",
    "/en/hr",
    "/about-us",
    "/en/about-us",
    "/english/contact-us",
    "/english/careers",
    "/ar/contact",
]

DISCOVERY_LINK_KEYWORDS = (
    "contact",
    "career",
    "recruit",
    "job",
    "vacanc",
    "hr",
    "human-resource",
    "human_resource",
    "employ",
    "faculty",
    "medicine",
    "pathology",
    "about",
    "تواصل",
    "اتصل",
    "وظائف",
    "التوظيف",
)


def _base_domain_for_search(website_url: str) -> str:
    dom = extract_root_domain(website_url)
    if not dom:
        return ""
    parts = dom.split(".")
    # e.g. medicalcity.ksu.edu.sa -> ksu.edu.sa
    if len(parts) >= 4 and parts[-1] in {"sa", "eg", "ae", "uk", "au", "qa", "kw"}:
        return ".".join(parts[-3:])
    return dom


def _pick_best_verified_email(
    candidates: list[str],
    website_url: str,
) -> tuple[str, list[str]]:
    """Rank, filter, and MX-verify candidate emails; return (best_email, all_valid_emails)."""
    ranked = _extract_emails_from_text(" ".join(candidates), website_url=website_url)
    valid_emails: list[str] = []
    mx_cache: dict[str, bool] = {}

    for em in ranked:
        dom = em.split("@", 1)[1].lower()
        # Only keep emails on the institution's own domain (or group domain if explicitly found on their page)
        local_toks = set(re.split(r"[._\-+]+", em.split("@", 1)[0].lower()))
        if local_toks & LOW_PRIORITY_EMAIL_TOKENS:
            continue
        if dom not in mx_cache:
            v = verify_email_address(em, website_url=website_url)
            mx_cache[dom] = bool(v["deliverable"])
        if not mx_cache[dom]:
            continue
        valid_emails.append(em)

    if not valid_emails:
        return "", []

    # Prefer HR/recruitment/careers/faculty/info on same org domain first
    def final_score(em: str) -> tuple[int, int, str]:
        local, dom = em.split("@", 1)
        same_org = 0 if _same_organization_domain(f"https://{dom}", website_url) else 1
        v = verify_email_address(em, website_url=website_url)
        role_rank = {
            "hr_direct": 0,
            "general_info": 1,
            "personal_or_unknown": 2,
            "non_hr": 5,
        }.get(v["role_type"], 3)
        return (same_org, role_rank, em.lower())

    valid_emails = sorted(set(valid_emails), key=final_score)
    return valid_emails[0], valid_emails[:6]


def _search_official_domain_emails_web(institution_name: str, website_url: str) -> list[str]:
    """Use DuckDuckGo strictly scoped to the institution's official domain to find published HR/contact emails."""
    if DDGS is None:
        return []
    dom = _base_domain_for_search(website_url)
    if not dom or is_recruitment_platform(f"https://{dom}"):
        return []

    found: list[str] = []
    queries = [
        f'site:{dom} ("@{dom}" OR careers OR recruitment OR hr OR email)',
        f'"{institution_name}" "@{dom}" (careers OR hr OR recruitment OR contact OR info)',
    ]
    for q in queries:
        try:
            with DDGS() as ddgs:
                results = list(ddgs.text(q, max_results=6))
            for r in results:
                blob = f"{r.get('title', '')} {r.get('body', '')} {r.get('href', '')}"
                extracted = _extract_emails_from_text(blob, website_url=website_url)
                for em in extracted:
                    if _same_organization_domain(f"https://{em.split('@', 1)[1]}", website_url):
                        found.append(em)
            if found:
                break
        except Exception:
            continue
    return found


def find_official_emails_for_institution(
    institution_name: str,
    website_url: str,
    career_page_url: str = "",
    use_web_fallback: bool = True,
) -> dict[str, Any]:
    """Deeply inspect an institution's official website & domain to discover verified HR/contact emails."""
    collected: list[str] = []
    visited: set[str] = set()

    def fetch_and_extract(client: httpx.Client, url: str) -> BeautifulSoup | None:
        if not url or url in visited or is_recruitment_platform(url):
            return None
        visited.add(url)
        try:
            resp = client.get(url, follow_redirects=True)
            if resp.status_code >= 400:
                return None
            ctype = resp.headers.get("content-type", "").lower()
            if "text/html" not in ctype and "application/xhtml" not in ctype:
                return None
            final_u = str(resp.url)
            if is_recruitment_platform(final_u):
                return None
            soup = BeautifulSoup(resp.text, "lxml")
            collected.extend(_extract_emails_from_text(soup.get_text(" "), resp.text, website_url=website_url))
            return soup
        except Exception:
            return None

    with httpx.Client(
        timeout=httpx.Timeout(connect=4.0, read=6.0, write=4.0, pool=4.0),
        headers=HEADERS,
        verify=False,
    ) as client:
        # 1. Crawl career page & homepage first
        home_soup = fetch_and_extract(client, website_url)
        career_soup = fetch_and_extract(client, career_page_url) if career_page_url and career_page_url != website_url else None

        # 2. Discover internal contact/career/HR/about links from homepage & career page
        internal_links: list[str] = []
        for s_obj, base in ((home_soup, website_url), (career_soup, career_page_url)):
            if s_obj is None:
                continue
            for a in s_obj.find_all("a", href=True):
                href = (a.get("href") or "").strip()
                if not href or href.startswith(("javascript:", "#", "tel:", "mailto:")):
                    continue
                full_u = urljoin(base, href)
                if full_u in visited or not _same_organization_domain(base, full_u):
                    continue
                txt = (a.get_text(" ", strip=True) or "").lower()
                low_u = full_u.lower()
                if any(k in txt or k in low_u for k in DISCOVERY_LINK_KEYWORDS):
                    if full_u not in internal_links:
                        internal_links.append(full_u)

        # Prioritize contact & career links (up to 6 internal pages)
        internal_links.sort(
            key=lambda u: (
                0 if any(k in u.lower() for k in ("career", "recruit", "hr", "job")) else
                1 if "contact" in u.lower() else 2
            )
        )
        for link in internal_links[:4]:
            fetch_and_extract(client, link)
            # Fast early exit if an HR-direct email was found on this domain
            if any(classify_email_role(e) == "hr_direct" for e in collected):
                break

        # 3. Probe common official contact/HR paths if homepage was reachable and still no email
        if home_soup is not None and not collected:
            base_clean = website_url.rstrip("/") + "/"
            for path in DEEP_CONTACT_PATHS[:5]:
                candidate_u = urljoin(base_clean, path.lstrip("/"))
                fetch_and_extract(client, candidate_u)
                if collected:
                    break

    # 4. Official-domain scoped web search fallback if still missing or only weak email
    best_em, valid_all = _pick_best_verified_email(collected, website_url)
    if use_web_fallback and (not best_em or verify_email_address(best_em, website_url)["role_type"] == "personal_or_unknown"):
        web_emails = _search_official_domain_emails_web(institution_name, website_url)
        if web_emails:
            collected.extend(web_emails)
            best_em, valid_all = _pick_best_verified_email(collected, website_url)

    return {
        "institution_name": institution_name,
        "website_url": website_url,
        "hr_email": best_em,
        "all_emails": valid_all,
        "pages_checked": len(visited),
    }


def enrich_missing_job_emails(
    db: JobDatabase,
    city: str | None = None,
    max_institutions: int = 35,
    use_web_fallback: bool = True,
) -> dict[str, Any]:
    """
    1. Propagate existing valid HR emails across duplicate rows of the same institution/domain.
    2. Deeply crawl & domain-search institutions still missing HR emails.
    3. Persist all newly discovered MX-verified emails back into SQLite.
    """
    jobs = db.list_jobs(city=city)
    if not jobs:
        return {"ok": True, "institutions_checked": 0, "emails_found": 0, "rows_updated": 0, "details": []}

    # Step 1: Propagate valid existing hr_email across rows sharing the same website domain or institution name
    known_by_domain: dict[str, tuple[str, list[str]]] = {}
    for j in jobs:
        em = (j.get("hr_email") or "").strip()
        if em and not j.get("email_bounced"):
            dom = extract_root_domain(j.get("website_url", ""))
            if dom and dom not in known_by_domain:
                known_by_domain[dom] = (em, j.get("all_emails") or [em])

    propagated_rows = 0
    for j in jobs:
        if not (j.get("hr_email") or "").strip():
            dom = extract_root_domain(j.get("website_url", ""))
            if dom and dom in known_by_domain:
                em, all_em = known_by_domain[dom]
                db.update_job_fields(j["id"], hr_email=em)
                j["hr_email"] = em
                propagated_rows += 1

    # Step 2: Collect unique institutions still missing a valid HR email
    missing_by_domain: dict[str, dict[str, Any]] = {}
    for j in jobs:
        if (j.get("hr_email") or "").strip():
            continue
        dom = extract_root_domain(j.get("website_url", ""))
        if not dom or dom in missing_by_domain:
            continue
        missing_by_domain[dom] = {
            "institution_name": j["institution_name"],
            "website_url": j["website_url"],
            "career_page_url": j.get("career_page_url", ""),
        }

    targets = list(missing_by_domain.values())[:max_institutions]
    discovered: list[dict[str, Any]] = []
    rows_updated = propagated_rows
    emails_found = 0

    if targets:
        ex = concurrent.futures.ThreadPoolExecutor(max_workers=10)
        try:
            futs = {
                ex.submit(
                    find_official_emails_for_institution,
                    t["institution_name"],
                    t["website_url"],
                    t["career_page_url"],
                    use_web_fallback,
                ): t
                for t in targets
            }
            done, not_done = concurrent.futures.wait(futs.keys(), timeout=25)
            for fut in not_done:
                fut.cancel()
            for fut in done:
                try:
                    res = fut.result()
                except Exception:
                    continue
                if res.get("hr_email"):
                    emails_found += 1
                    discovered.append(res)
                    target_dom = extract_root_domain(res["website_url"])
                    # Update ALL job rows belonging to this institution's domain
                    for j in jobs:
                        if not (j.get("hr_email") or "").strip():
                            if extract_root_domain(j.get("website_url", "")) == target_dom:
                                db.update_job_fields(j["id"], hr_email=res["hr_email"])
                                rows_updated += 1
        finally:
            ex.shutdown(wait=False, cancel_futures=True)

    return {
        "ok": True,
        "institutions_checked": len(targets),
        "emails_found": emails_found,
        "propagated_rows": propagated_rows,
        "rows_updated": rows_updated,
        "details": discovered,
        "message": (
            f"Deep scan complete: checked {len(targets)} institutions, discovered {emails_found} new verified HR/official email(s), "
            f"and updated {rows_updated} job row(s)."
        ),
    }
