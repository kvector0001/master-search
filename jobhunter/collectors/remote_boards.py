"""Remote-only job boards with open feeds: Himalayas (public jobs API) and We Work Remotely (RSS).

Both sites' robots.txt allow these paths (checked 17 Dec 2026). No login or email needed.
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
