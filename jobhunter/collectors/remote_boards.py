"""Remote-only job boards with open feeds: Himalayas (public jobs API), We Work Remotely (RSS),
and since 20 Dec 2026 Remote OK, Jobicy and Working Nomads (public JSON feeds).

The sites' robots.txt allow these paths (checked 17 and 20 Dec 2026). No login or email needed.
Remote OK and Jobicy ask to be credited with a link back: every job keeps its link on their site and
the page says "via Remote OK" / "via Jobicy".
Every job is remote; `location` says who may apply ("Remote - India, United States",
"Remote - Anywhere in the World"). Ads that limit the job to other countries in their text are
skipped, since rules.location_bucket can only see the location line.
"""
from __future__ import annotations

import html
import re
import xml.etree.ElementTree as ET
from urllib.parse import quote

from ..web import Web
from .ats import Job

HIMALAYAS = "https://himalayas.app/jobs/api/search?q={q}&offset={offset}"
WWR = "https://weworkremotely.com/categories/{cat}.rss"
REMOTEOK = "https://remoteok.com/api"
JOBICY = "https://jobicy.com/api/v2/remote-jobs?count=100"
WORKINGNOMADS = "https://www.workingnomads.com/api/exposed_jobs/"
WWR_CATEGORIES = ["remote-management-and-finance-jobs", "remote-product-jobs",
                  "remote-back-end-programming-jobs", "remote-full-stack-programming-jobs",
                  "remote-devops-sysadmin-jobs", "all-other-remote-jobs"]

# "US only", "must be based in the UK", "| Germany | Remote" ...
ELSEWHERE = re.compile(
    r"\b(US|U\.S\.|USA|United States|Canada|UK|United Kingdom|Europe|EU|EMEA|LATAM|Germany|Ireland|Spain|"
    r"Sweden|Brazil|Mexico|Australia)\b[^.]{0,40}\b(only|based|located|resid|eligib)|"
    r"(must|need to|required to) (be|reside|live)[^.]{0,30}\b(US|USA|United States|Canada|UK|Europe|EU)\b|"
    r"\|\s*(UK|Sweden|Spain|Ireland|Germany|US|USA|Canada|Australia)\s*\|", re.I)


def plain(text: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", text or ""))).strip()


def limited_elsewhere(title: str, text: str) -> bool:
    return bool(ELSEWHERE.search(f"{title} {text[:4000]}"))


def himalayas(web: Web, titles: list[str], pages: int = 1) -> tuple[list[Job], int]:
    """Search once per wanted title. Returns (jobs, how many were skipped as other-country only)."""
    jobs: dict[str, Job] = {}
    skipped = 0
    for title in sorted({t.casefold() for t in titles}):
        for page in range(pages):
            data = web.get(HIMALAYAS.format(q=quote(title), offset=page * 20), timeout=30).json()
            found = data.get("jobs") or []
            for j in found:
                url = j.get("applicationLink") or j.get("guid") or ""
                if not url or url in jobs:
                    continue
                text = plain(j.get("description") or j.get("excerpt") or "")
                if limited_elsewhere(j.get("title", ""), text):
                    skipped += 1
                    continue
                where = ", ".join(j.get("locationRestrictions") or []) or "Worldwide"
                jobs[url] = Job(source="himalayas", external_id=str(j.get("guid") or url),
                                title=" ".join((j.get("title") or "").split()),
                                company=j.get("companyName") or "", company_country="",
                                location=f"Remote - {where}", url=url, remote=True, description=text,
                                posted_at=str(j.get("pubDate") or "")[:10])
            if len(found) < 20:
                break
    return list(jobs.values()), skipped


def weworkremotely(web: Web) -> tuple[list[Job], int]:
    jobs: dict[str, Job] = {}
    skipped = 0
    for cat in WWR_CATEGORIES:
        root = ET.fromstring(web.get(WWR.format(cat=cat), timeout=30).content)
        for it in root.iter("item"):
            url = it.findtext("link") or ""
            if not url or url in jobs:
                continue
            company, _, title = (it.findtext("title") or "").partition(": ")
            if not title:
                company, title = "", company
            text = plain(it.findtext("description") or "")
            if limited_elsewhere(title, text):
                skipped += 1
                continue
            region = (it.findtext("region") or "").strip() or "Anywhere in the World"
            jobs[url] = Job(source="weworkremotely", external_id=url, title=" ".join(title.split()),
                            company=company.strip(), company_country="", location=f"Remote - {region}",
                            url=url, remote=True, description=text)
    return list(jobs.values()), skipped


def _board_job(source: str, url: str, title: str, company: str, where: str, text: str,
               posted: str = "", apply_url: str = "") -> Job:
    j = Job(source=source, external_id=url, title=" ".join((title or "").split()), company=(company or "").strip(),
            company_country="", location=f"Remote - {where or 'Worldwide'}", url=url, remote=True,
            description=text, posted_at=(posted or "")[:10])
    if apply_url and not any(h in apply_url for h in ("remoteok.com", "jobicy.com", "workingnomads.com")):
        j.apply_url = apply_url
    return j


def _collect(source: str, items, fields) -> tuple[list[Job], int]:
    jobs: dict[str, Job] = {}
    skipped = 0
    for it in items:
        if not isinstance(it, dict):
            continue
        url, title, company, where, text, posted, apply_url = fields(it)
        text = plain(text)
        if not url or not title or url in jobs:
            continue
        if limited_elsewhere(title, f"{where} {text}"):
            skipped += 1
            continue
        jobs[url] = _board_job(source, url, title, company, where, text, str(posted or ""), apply_url or "")
    return list(jobs.values()), skipped


def remoteok(web: Web) -> tuple[list[Job], int]:
    """Remote OK's latest jobs (one call; the first item is their legal notice)."""
    data = web.get(REMOTEOK, timeout=40).json()
    return _collect("remoteok", data[1:] if isinstance(data, list) else [], lambda j: (
        j.get("url"), j.get("position"), j.get("company"), j.get("location"), j.get("description"),
        j.get("date"), j.get("apply_url")))


def jobicy(web: Web) -> tuple[list[Job], int]:
    data = web.get(JOBICY, timeout=40).json()
    return _collect("jobicy", data.get("jobs") or [], lambda j: (
        j.get("url"), j.get("jobTitle"), j.get("companyName"), j.get("jobGeo"), j.get("jobDescription"),
        j.get("pubDate"), ""))


def workingnomads(web: Web) -> tuple[list[Job], int]:
    data = web.get(WORKINGNOMADS, timeout=40).json()
    return _collect("workingnomads", data if isinstance(data, list) else [], lambda j: (
        j.get("url"), j.get("title"), j.get("company_name"), j.get("location"), j.get("description"),
        j.get("pub_date"), ""))
