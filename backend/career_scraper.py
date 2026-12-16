"""Direct institutional discovery & career-page crawler (strictly excluding recruitment platforms)."""

from __future__ import annotations

import concurrent.futures
import re
from typing import Any
from urllib.parse import urljoin, urlparse

import httpx
from bs4 import BeautifulSoup

from backend.config import (
    CAREER_LINK_KEYWORDS,
    CAREER_PATH_CANDIDATES,
    CURATED_CITY_INSTITUTIONS,
    RECRUITMENT_PLATFORM_DOMAINS,
)

try:
    from ddgs import DDGS
except Exception:
    DDGS = None


HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9,ar;q=0.8",
}

EMAIL_REGEX = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,10}\b")

HR_EMAIL_PRIORITY_PREFIXES = (
    "career",
    "careers",
    "recruit",
    "recruitment",
    "hr",
    "jobs",
    "job",
    "cv",
    "talent",
    "hiring",
    "employment",
    "medical.recruitment",
    "physician",
    "faculty",
    "academic",
    "apply",
    "info",
)

IGNORED_EMAIL_SUBSTRINGS = (
    "example.com",
    "example.org",
    "example.net",
    "domain.com",
    "yourdomain.com",
    "yoursite.com",
    "company.com",
    "website.com",
    "email.com",
    "test.com",
    "sentry.io",
    "wixpress",
    "noreply",
    "no-reply",
    "donotreply",
    "webmaster",
    "privacy@",
    "abuse@",
    "postmaster",
    ".png",
    ".jpg",
    ".jpeg",
    ".svg",
    ".webp",
    ".gif",
)

LOW_PRIORITY_EMAIL_TOKENS = {
    "invest",
    "investor",
    "investors",
    "ir",
    "sales",
    "marketing",
    "billing",
    "invoice",
    "press",
    "media",
    "legal",
    "complaints",
    "appointments",
    "itsupport",
    "ithelp",
    "helpdesk",
}

# Medical/Lab/Academic keywords used to spot relevant job postings on career pages
RELEVANT_MEDICAL_TERMS = {
    "pathology",
    "pathologist",
    "clinical pathology",
    "laboratory",
    "lab ",
    "hematology",
    "haematology",
    "hematopatholog",
    "clinical chemistry",
    "biochemistry",
    "immunology",
    "histocompatibility",
    "hla",
    "flow cytometry",
    "blood bank",
    "transfusion",
    "parasitology",
    "microbiology",
    "senior registrar",
    "registrar",
    "specialist",
    "consultant",
    "physician",
    "medical director",
    "quality",
    "accreditation",
    "lecturer",
    "assistant professor",
    "faculty",
    "medicine",
    "medical education",
    "academic",
    "diagnostics",
}


def extract_root_domain(url: str) -> str:
    try:
        host = urlparse(url).netloc.lower().strip()
        if ":" in host:
            host = host.split(":", 1)[0]
        if host.startswith("www."):
            host = host[4:]
        return host
    except Exception:
        return ""


def is_recruitment_platform(url: str) -> bool:
    """Strictly return True if the URL belongs to a job board / recruitment platform."""
    domain = extract_root_domain(url)
    if not domain:
        return True
    for blocked in RECRUITMENT_PLATFORM_DOMAINS:
        if domain == blocked or domain.endswith(f".{blocked}"):
            return True
    return False


def _same_organization_domain(url_a: str, url_b: str) -> bool:
    dom_a = extract_root_domain(url_a)
    dom_b = extract_root_domain(url_b)
    if not dom_a or not dom_b:
        return False
    parts_a = dom_a.split(".")
    parts_b = dom_b.split(".")
    # Match last 2 labels (or 3 for .edu.sa / .med.sa / .com.sa / .org.sa)
    suffix_len = 3 if (len(parts_a) >= 3 and parts_a[-1] in {"sa", "eg", "ae", "uk", "au", "qa", "kw"}) else 2
    base_a = ".".join(parts_a[-suffix_len:])
    base_b = ".".join(parts_b[-suffix_len:])
    return base_a == base_b


def _decode_cf_email(hex_str: str) -> str:
    """Decode Cloudflare email protection hex strings (data-cfemail)."""
    try:
        key = int(hex_str[:2], 16)
        return "".join(
            chr(int(hex_str[i : i + 2], 16) ^ key)
            for i in range(2, len(hex_str), 2)
        )
    except Exception:
        return ""


def _extract_emails_from_text(text: str, html: str = "", website_url: str = "") -> list[str]:
    found = set(EMAIL_REGEX.findall(text or ""))
    if html:
        for m in re.findall(r"mailto:([A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,10})", html, re.I):
            found.add(m)
        for cf in re.findall(r'data-cfemail="([0-9a-fA-F]+)"', html):
            decoded = _decode_cf_email(cf)
            if EMAIL_REGEX.fullmatch(decoded):
                found.add(decoded)
    cleaned: list[str] = []
    for email_addr in found:
        low = email_addr.lower()
        if any(bad in low for bad in IGNORED_EMAIL_SUBSTRINGS):
            continue
        if len(email_addr) > 80:
            continue
        cleaned.append(email_addr)

    def email_rank(em: str) -> tuple[int, int, str]:
        local, dom = em.split("@", 1)
        local_low = local.lower()
        tokens = [t for t in re.split(r"[._\-+]+", local_low) if t]
        token_set = set(tokens)

        # Prefer emails belonging to the institution's own domain
        org_penalty = 0 if (not website_url or _same_organization_domain(f"https://{dom}", website_url)) else 1

        # Strongly deprioritize investor/sales/billing/media addresses
        if token_set & LOW_PRIORITY_EMAIL_TOKENS:
            return (2, 100, em.lower())

        # Whole-token match so 'hr' never matches personal names like 'aghrir' or 'alshehri'
        for idx, pref in enumerate(HR_EMAIL_PRIORITY_PREFIXES):
            if pref in token_set or (len(pref) >= 5 and local_low.startswith(pref)):
                return (org_penalty, idx, em.lower())

        return (org_penalty, len(HR_EMAIL_PRIORITY_PREFIXES) + 5, em.lower())

    return sorted(set(cleaned), key=email_rank)


def discover_via_osm_overpass(
    city: str,
    categories: list[str],
    max_per_category: int = 12,
) -> list[dict[str, str]]:
    """Discover real institutions with official websites in any city via OSM Nominatim + Overpass."""
    discovered: list[dict[str, str]] = []
    try:
        timeout = httpx.Timeout(connect=4.0, read=10.0, write=4.0, pool=4.0)
        with httpx.Client(timeout=timeout, headers={"User-Agent": "DirectCareerJobSeeker/1.0"}) as client:
            nom = client.get(
                "https://nominatim.openstreetmap.org/search",
                params={"q": city, "format": "json", "limit": 1},
            )
            nom.raise_for_status()
            places = nom.json()
            if not places:
                return []
            bbox = places[0].get("boundingbox")
            if not bbox or len(bbox) != 4:
                return []
            south, north, west, east = bbox

            tag_clauses: list[str] = []
            if "Hospital" in categories:
                tag_clauses.append(f'nwr["amenity"="hospital"]["website"]({south},{west},{north},{east});')
            if "Medical Lab" in categories or "Pathology Lab" in categories:
                tag_clauses.append(f'nwr["healthcare"="laboratory"]["website"]({south},{west},{north},{east});')
                tag_clauses.append(f'nwr["amenity"="clinic"]["name"~"Lab|Patholog|Diagnostic|مختبر",i]["website"]({south},{west},{north},{east});')
            if "University" in categories:
                tag_clauses.append(f'nwr["amenity"="university"]["website"]({south},{west},{north},{east});')

            if not tag_clauses:
                return []

            overpass_query = f"[out:json][timeout:10];({''.join(tag_clauses)});out center tags 60;"
            ov = client.post(
                "https://overpass-api.de/api/interpreter",
                data={"data": overpass_query},
            )
            ov.raise_for_status()
            elements = ov.json().get("elements", [])

        counts: dict[str, int] = {}
        for el in elements:
            tags = el.get("tags") or {}
            name = tags.get("name:en") or tags.get("name") or ""
            website = tags.get("website") or tags.get("contact:website") or ""
            if not name or not website:
                continue
            if not website.startswith(("http://", "https://")):
                website = f"https://{website}"
            if is_recruitment_platform(website):
                continue

            amenity = (tags.get("amenity") or "").lower()
            healthcare = (tags.get("healthcare") or "").lower()
            name_low = name.lower()
            if amenity == "university" or "university" in name_low or "college" in name_low:
                cat = "University"
            elif "pathology" in name_low or "diagnostic" in name_low:
                cat = "Pathology Lab" if "Pathology Lab" in categories else "Medical Lab"
            elif healthcare == "laboratory" or "lab" in name_low or "مختبر" in name_low:
                cat = "Medical Lab" if "Medical Lab" in categories else "Pathology Lab"
            else:
                cat = "Hospital"

            if cat not in categories:
                continue
            if counts.get(cat, 0) >= max_per_category:
                continue
            counts[cat] = counts.get(cat, 0) + 1
            discovered.append(
                {
                    "name": name.strip(),
                    "category": cat,
                    "website": website.strip(),
                    "career_url": "",
                    "osm_email": tags.get("email") or tags.get("contact:email") or "",
                }
            )
    except Exception:
        return discovered
    return discovered


def discover_via_web_search(
    city: str,
    categories: list[str],
    max_results_per_cat: int = 8,
) -> list[dict[str, str]]:
    """
    Search for official websites & direct career pages of Hospitals, Medical Labs,
    Pathology Labs, and Universities in the target city — strictly excluding recruitment platforms.
    """
    if DDGS is None:
        return []

    query_templates = {
        "Hospital": f'"{city}" hospital official website careers OR jobs -linkedin -indeed -bayt -glassdoor -gulftalent',
        "Medical Lab": f'"{city}" "medical laboratory" OR "medical labs" official website careers -linkedin -indeed -bayt -glassdoor',
        "Pathology Lab": f'"{city}" "pathology lab" OR "diagnostics laboratory" careers -linkedin -indeed -bayt -glassdoor',
        "University": f'"{city}" university "college of medicine" OR "faculty of medicine" careers OR jobs -linkedin -indeed -bayt',
    }

    found: list[dict[str, str]] = []
    seen_domains: set[str] = set()

    for cat in categories:
        q = query_templates.get(cat)
        if not q:
            continue
        try:
            with DDGS() as ddgs:
                results = list(ddgs.text(q, max_results=max_results_per_cat * 2))
        except Exception:
            continue

        added_for_cat = 0
        for r in results:
            href = (r.get("href") or r.get("link") or "").strip()
            title = (r.get("title") or "").strip()
            if not href or is_recruitment_platform(href):
                continue
            domain = extract_root_domain(href)
            if not domain or domain in seen_domains:
                continue
            seen_domains.add(domain)

            parsed = urlparse(href)
            homepage = f"{parsed.scheme}://{parsed.netloc}"
            is_career_href = any(k in href.lower() for k in ("career", "job", "vacanc", "recruit", "employ"))
            clean_name = re.split(r"\s*[\-|–|—|\|:]\s*", title)[0].strip() or domain
            if len(clean_name) < 3:
                clean_name = domain

            found.append(
                {
                    "name": clean_name[:90],
                    "category": cat,
                    "website": homepage,
                    "career_url": href if is_career_href else "",
                }
            )
            added_for_cat += 1
            if added_for_cat >= max_results_per_cat:
                break
    return found


def _fetch_html(client: httpx.Client, url: str) -> tuple[str, str]:
    """Fetch a URL and return (final_url, html_text) or ('', '')."""
    try:
        resp = client.get(url, follow_redirects=True)
        if resp.status_code >= 400:
            return "", ""
        ctype = resp.headers.get("content-type", "").lower()
        if "text/html" not in ctype and "application/xhtml" not in ctype:
            return "", ""
        final_url = str(resp.url)
        if is_recruitment_platform(final_url):
            return "", ""
        return final_url, resp.text
    except Exception:
        return "", ""


def _find_career_and_contact_links(base_url: str, soup: BeautifulSoup) -> tuple[str, str]:
    career_link = ""
    contact_link = ""
    for a in soup.find_all("a", href=True):
        href = (a.get("href") or "").strip()
        if not href or href.startswith(("javascript:", "#", "tel:", "mailto:")):
            continue
        full_url = urljoin(base_url, href)
        if is_recruitment_platform(full_url):
            continue
        text = (a.get_text(" ", strip=True) or "").lower()
        href_low = full_url.lower()

        if not career_link and _same_organization_domain(base_url, full_url):
            if any(k in text or k in href_low for k in CAREER_LINK_KEYWORDS):
                career_link = full_url
        if not contact_link and _same_organization_domain(base_url, full_url):
            if any(k in text or k in href_low for k in ("contact", "contact-us", "تواصل", "اتصل")):
                contact_link = full_url
    return career_link, contact_link


def _extract_job_listings_from_page(
    page_url: str,
    soup: BeautifulSoup,
    target_titles: list[str],
) -> list[dict[str, Any]]:
    """Extract matching job postings directly from an institution's career page HTML."""
    title_tokens = set()
    for t in target_titles:
        for w in re.findall(r"[a-zA-Z]{4,}", t.lower()):
            if w not in {"with", "from", "that", "this", "head", "unit", "lead", "member"}:
                title_tokens.add(w)
    match_terms = title_tokens | RELEVANT_MEDICAL_TERMS

    found_jobs: list[dict[str, Any]] = []
    seen_titles: set[str] = set()

    # Check links and headings that look like job listings
    for tag in soup.find_all(["a", "h2", "h3", "h4", "li"]):
        text = re.sub(r"\s+", " ", tag.get_text(" ", strip=True))
        if len(text) < 8 or len(text) > 130:
            continue
        low = text.lower()

        # Skip navigation chrome
        if low in {"careers", "jobs", "apply now", "join us", "contact us", "home", "about us", "search jobs"}:
            continue

        matched_keywords = [term for term in match_terms if term in low]
        # Require at least one clinical/lab/academic/role keyword
        if not matched_keywords:
            continue
        # Must look like a job title or opening rather than a long marketing sentence
        if len(text.split()) > 16:
            continue

        href = ""
        if tag.name == "a" and tag.get("href"):
            href = urljoin(page_url, tag["href"])
        else:
            inner_a = tag.find("a", href=True)
            if inner_a:
                href = urljoin(page_url, inner_a["href"])

        if href and is_recruitment_platform(href):
            continue
        job_url = href or page_url

        key = text.lower()
        if key in seen_titles:
            continue
        seen_titles.add(key)

        # Grab nearby context text as requirements snippet
        parent_text = ""
        if tag.parent:
            parent_text = re.sub(r"\s+", " ", tag.parent.get_text(" ", strip=True))[:450]

        found_jobs.append(
            {
                "job_title": text,
                "job_url": job_url,
                "requirements_snippet": parent_text,
                "matched_keywords": matched_keywords[:8],
            }
        )
        if len(found_jobs) >= 6:
            break

    return found_jobs


def _score_match(
    category: str,
    job_title: str,
    requirements: str,
    hr_email: str,
    is_specific_listing: bool,
    target_titles: list[str],
    cv_keywords: list[str],
) -> tuple[float, list[str]]:
    score = 35.0
    combined = f"{job_title} {requirements}".lower()
    matched_titles: list[str] = []

    for t in target_titles:
        t_words = [w for w in re.findall(r"[a-zA-Z]{4,}", t.lower()) if w not in {"clinical", "medical"}]
        if t.lower() in combined or (t_words and sum(1 for w in t_words if w in combined) >= max(1, len(t_words) // 2)):
            matched_titles.append(t)

    if matched_titles:
        score += min(30.0, 12.0 + len(matched_titles) * 4.0)

    cv_hits = sum(1 for kw in cv_keywords if kw.lower() in combined)
    score += min(15.0, cv_hits * 3.0)

    if is_specific_listing:
        score += 12.0
    if hr_email:
        score += 8.0
    if category in {"Hospital", "Pathology Lab", "Medical Lab", "University"}:
        score += 4.0

    # Suggest top relevant titles for open career portals
    if not matched_titles:
        cat_map = {
            "Hospital": ["Senior Registrar in Clinical Pathology", "Clinical Pathologist"],
            "Medical Lab": ["Medical Laboratory Director", "Clinical Pathology Specialist"],
            "Pathology Lab": ["Reference Laboratory Clinical Pathologist", "Hematopathology Laboratory Physician"],
            "University": ["Assistant Professor of Clinical Pathology", "Lecturer in Clinical Pathology"],
        }
        matched_titles = [t for t in target_titles if any(c.lower() in t.lower() for c in cat_map.get(category, []))][:3] or target_titles[:3]

    return round(min(99.0, score), 1), matched_titles[:5]


def _crawl_single_institution(
    inst: dict[str, str],
    city: str,
    target_titles: list[str],
    cv_keywords: list[str],
) -> list[dict[str, Any]]:
    """Crawl one institution's official website & career page directly (no job boards)."""
    name = inst["name"]
    category = inst["category"]
    website = inst["website"]
    preset_career_url = inst.get("career_url", "")
    emails_collected: list[str] = []
    if inst.get("osm_email"):
        emails_collected.append(inst["osm_email"])

    career_url = preset_career_url
    career_html = ""
    career_soup: BeautifulSoup | None = None
    page_summary_text = ""

    with httpx.Client(
        timeout=httpx.Timeout(connect=3.5, read=5.0, write=3.5, pool=3.5),
        headers=HEADERS,
        verify=False,  # Many regional hospital portals have incomplete SSL chains
    ) as client:
        # 1. Try preset career URL first if known
        if career_url and not is_recruitment_platform(career_url):
            final_u, html = _fetch_html(client, career_url)
            if html:
                career_url = final_u
                career_html = html
                career_soup = BeautifulSoup(html, "lxml")
                emails_collected.extend(_extract_emails_from_text(career_soup.get_text(" "), html))

        # 2. Fetch homepage to discover career/contact links & emails if needed
        home_reachable = False
        if not career_html or not emails_collected:
            home_final, home_html = _fetch_html(client, website)
            if home_html:
                home_reachable = True
                home_soup = BeautifulSoup(home_html, "lxml")
                emails_collected.extend(_extract_emails_from_text(home_soup.get_text(" "), home_html))
                found_career, found_contact = _find_career_and_contact_links(home_final or website, home_soup)

                if not career_html and found_career:
                    cu, ch = _fetch_html(client, found_career)
                    if ch:
                        career_url = cu
                        career_html = ch
                        career_soup = BeautifulSoup(ch, "lxml")
                        emails_collected.extend(_extract_emails_from_text(career_soup.get_text(" "), ch))

                # Check contact page if we still haven't found an HR/official email
                if not emails_collected and found_contact:
                    _, contact_html = _fetch_html(client, found_contact)
                    if contact_html:
                        c_soup = BeautifulSoup(contact_html, "lxml")
                        emails_collected.extend(_extract_emails_from_text(c_soup.get_text(" "), contact_html))

        # 3. Only probe common career paths if the homepage actually responded (avoid hanging on unreachable hosts)
        if not career_html and home_reachable:
            for path in CAREER_PATH_CANDIDATES[:3]:
                candidate_url = urljoin(website.rstrip("/") + "/", path.lstrip("/"))
                cu, ch = _fetch_html(client, candidate_url)
                if ch:
                    career_url = cu
                    career_html = ch
                    career_soup = BeautifulSoup(ch, "lxml")
                    emails_collected.extend(_extract_emails_from_text(career_soup.get_text(" "), ch))
                    break

    # Rank deduplicated emails (HR/careers prioritized, whole-token matched, institution domain preferred)
    ranked_emails = _extract_emails_from_text(" ".join(emails_collected), website_url=website)
    # Do not select a known non-HR address (e.g., invest@) as primary HR email if better ones are missing
    primary_email = ""
    for candidate_em in ranked_emails:
        local_toks = set(re.split(r"[._\-+]+", candidate_em.split("@", 1)[0].lower()))
        if not (local_toks & LOW_PRIORITY_EMAIL_TOKENS):
            primary_email = candidate_em
            break

    final_career_url = career_url or website
    results: list[dict[str, Any]] = []

    if career_soup is not None:
        # Remove script/style noise
        for tag in career_soup(["script", "style", "noscript"]):
            tag.decompose()
        page_summary_text = re.sub(r"\s+", " ", career_soup.get_text(" ", strip=True))[:700]
        listings = _extract_job_listings_from_page(final_career_url, career_soup, target_titles)

        for listing in listings:
            score, matched_titles = _score_match(
                category=category,
                job_title=listing["job_title"],
                requirements=listing["requirements_snippet"],
                hr_email=primary_email,
                is_specific_listing=True,
                target_titles=target_titles,
                cv_keywords=cv_keywords,
            )
            results.append(
                {
                    "city": city,
                    "institution_name": name,
                    "category": category,
                    "website_url": website,
                    "career_page_url": final_career_url,
                    "job_title": listing["job_title"],
                    "job_url": listing["job_url"],
                    "hr_email": primary_email,
                    "all_emails": ranked_emails[:5],
                    "requirements": listing["requirements_snippet"] or page_summary_text,
                    "matched_titles": matched_titles,
                    "match_score": score,
                    "source": "direct_career_listing",
                    "status": "New",
                }
            )

    # Always include a verified institutional direct-career entry if no static HTML listings were parsed
    # (Many major hospitals/universities use JS career portals or accept direct medical staff applications)
    if not results:
        default_role_by_cat = {
            "Hospital": "Direct Career Portal — Senior Registrar / Clinical Pathologist",
            "Medical Lab": "Direct Career Portal — Medical Laboratory Director / Clinical Pathologist",
            "Pathology Lab": "Direct Career Portal — Clinical Pathology / Reference Lab Specialist",
            "University": "Direct Career Portal — Assistant Professor / Lecturer in Clinical Pathology",
        }
        fallback_title = default_role_by_cat.get(category, "Direct Career Portal — Clinical Pathology Application")
        req_text = (
            page_summary_text
            if page_summary_text
            else (
                f"Official career section of {name} ({category}) in {city}. "
                f"Direct institutional application for {fallback_title.split('—')[-1].strip()}."
            )
        )
        score, matched_titles = _score_match(
            category=category,
            job_title=fallback_title,
            requirements=req_text,
            hr_email=primary_email,
            is_specific_listing=False,
            target_titles=target_titles,
            cv_keywords=cv_keywords,
        )
        results.append(
            {
                "city": city,
                "institution_name": name,
                "category": category,
                "website_url": website,
                "career_page_url": final_career_url,
                "job_title": fallback_title,
                "job_url": final_career_url,
                "hr_email": primary_email,
                "all_emails": ranked_emails[:5],
                "requirements": req_text,
                "matched_titles": matched_titles,
                "match_score": score,
                "source": "direct_career_portal",
                "status": "New",
            }
        )

    return results


def search_direct_career_jobs(
    city: str,
    categories: list[str],
    target_titles: list[str],
    cv_keywords: list[str] | None = None,
    use_osm: bool = True,
    use_web_search: bool = True,
    max_institutions: int = 30,
) -> dict[str, Any]:
    """
    Discover Hospitals, Medical Labs, Pathology Labs, and Universities in `city`,
    then crawl ONLY their official websites' career sections (never recruitment platforms).
    """
    city_clean = city.strip()
    city_key = city_clean.lower().split(",")[0].strip()
    cv_keywords = cv_keywords or []

    candidates: list[dict[str, str]] = []
    seen_domains: set[str] = set()

    def add_candidate(item: dict[str, str]) -> None:
        website = item.get("website", "").strip()
        if not website or is_recruitment_platform(website):
            return
        if item.get("category") not in categories:
            return
        dom = extract_root_domain(website)
        if not dom or dom in seen_domains:
            return
        seen_domains.add(dom)
        candidates.append(item)

    # 1. Curated verified institutions for major cities (if available)
    for key, entries in CURATED_CITY_INSTITUTIONS.items():
        if key in city_key or city_key in key:
            for e in entries:
                add_candidate(dict(e))

    # 2 & 3. Run live OSM + DuckDuckGo discovery concurrently with strict time budget
    osm_count = 0
    web_count = 0
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as disc_exec:
        osm_fut = disc_exec.submit(discover_via_osm_overpass, city_clean, categories) if use_osm else None
        web_fut = (
            disc_exec.submit(discover_via_web_search, city_clean, categories)
            if (use_web_search and len(candidates) < max_institutions)
            else None
        )
        if osm_fut is not None:
            try:
                for e in osm_fut.result(timeout=14):
                    before = len(candidates)
                    add_candidate(e)
                    if len(candidates) > before:
                        osm_count += 1
            except Exception:
                pass
        if web_fut is not None:
            try:
                for e in web_fut.result(timeout=14):
                    before = len(candidates)
                    add_candidate(e)
                    if len(candidates) > before:
                        web_count += 1
            except Exception:
                pass

    # Ensure balanced coverage across all requested categories up to max_institutions
    if len(candidates) > max_institutions:
        by_cat: dict[str, list[dict[str, str]]] = {c: [] for c in categories}
        for inst in candidates:
            by_cat.setdefault(inst["category"], []).append(inst)
        balanced: list[dict[str, str]] = []
        idx = 0
        while len(balanced) < max_institutions:
            added_any = False
            for c in categories:
                bucket = by_cat.get(c, [])
                if idx < len(bucket) and len(balanced) < max_institutions:
                    balanced.append(bucket[idx])
                    added_any = True
            if not added_any:
                break
            idx += 1
        candidates = balanced

    # 4. Crawl all discovered institutions' official websites & career sections in parallel
    all_jobs: list[dict[str, Any]] = []
    executor = concurrent.futures.ThreadPoolExecutor(max_workers=10)
    try:
        future_map = {
            executor.submit(_crawl_single_institution, inst, city_clean, target_titles, cv_keywords): inst
            for inst in candidates
        }
        done, not_done = concurrent.futures.wait(future_map.keys(), timeout=22)
        for fut in done:
            try:
                all_jobs.extend(fut.result())
            except Exception:
                continue
        # For any institution whose portal timed out, still surface its verified official career URL
        for fut in not_done:
            fut.cancel()
            inst = future_map[fut]
            cat = inst["category"]
            career_u = inst.get("career_url") or inst["website"]
            default_role_by_cat = {
                "Hospital": "Direct Career Portal — Senior Registrar / Clinical Pathologist",
                "Medical Lab": "Direct Career Portal — Medical Laboratory Director / Clinical Pathologist",
                "Pathology Lab": "Direct Career Portal — Clinical Pathology / Reference Lab Specialist",
                "University": "Direct Career Portal — Assistant Professor / Lecturer in Clinical Pathology",
            }
            fallback_title = default_role_by_cat.get(cat, "Direct Career Portal — Clinical Pathology Application")
            req_text = f"Official career portal of {inst['name']} ({cat}) in {city_clean}."
            score, matched_titles = _score_match(
                category=cat,
                job_title=fallback_title,
                requirements=req_text,
                hr_email=inst.get("osm_email", ""),
                is_specific_listing=False,
                target_titles=target_titles,
                cv_keywords=cv_keywords,
            )
            all_jobs.append(
                {
                    "city": city_clean,
                    "institution_name": inst["name"],
                    "category": cat,
                    "website_url": inst["website"],
                    "career_page_url": career_u,
                    "job_title": fallback_title,
                    "job_url": career_u,
                    "hr_email": inst.get("osm_email", ""),
                    "all_emails": [inst["osm_email"]] if inst.get("osm_email") else [],
                    "requirements": req_text,
                    "matched_titles": matched_titles,
                    "match_score": score,
                    "source": "direct_career_portal",
                    "status": "New",
                }
            )
    finally:
        executor.shutdown(wait=False, cancel_futures=True)

    all_jobs.sort(key=lambda x: (-float(x.get("match_score", 0)), x.get("institution_name", "")))
    return {
        "city": city_clean,
        "institutions_scanned": len(candidates),
        "osm_discovered": osm_count,
        "web_discovered": web_count,
        "jobs_found": len(all_jobs),
        "jobs": all_jobs,
    }
