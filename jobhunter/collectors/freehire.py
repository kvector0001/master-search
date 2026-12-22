"""freehire.me as a job source (22 Dec 2026): a free, open-source job aggregator that reads company
career boards at a scale this tool cannot, with a public JSON API that invites scripts.

No key: free for personal, non-commercial use (300 searches a minute per IP; this asks far fewer).
The agent search returns the full ad as plain text, so these jobs are scored on the whole ad.
Searches: the candidates' wanted titles, 5 to a query (freehire's OR, title only), twice: jobs in
the home cities, and remote jobs open to India. Only jobs freehire first saw in the last `days` days.
Each job keeps its page on freehire as the link (the employer's own link is not in the free API).
"""
from __future__ import annotations

import html
import re

from ..web import Web
from .ats import Job

SEARCH = "https://freehire.me/api/v1/agent/jobs/search"
PAGE = "https://freehire.me/jobs/{slug}"
PER_QUERY = 5          # freehire's OR takes at most 5 alternatives
LIMIT = 100            # results a page (its maximum)


def _queries(titles: list[str]) -> list[str]:
    clean = sorted({" ".join(re.sub(r'["()]', " ", t).split()).casefold() for t in titles if t.strip()})
    return [" OR ".join(f'title:"{t}"' for t in clean[i:i + PER_QUERY]) for i in range(0, len(clean), PER_QUERY)]


def _job(h: dict) -> Job | None:
    slug = h.get("public_slug")
    if not slug or (h.get("reality") or {}).get("class") == "stale":
        return None
    remote = h.get("work_mode") == "remote"
    where = h.get("location") or ", ".join(c.upper() for c in h.get("countries") or [])
    text = html.unescape(h.get("description") or "").strip()
    return Job(source="freehire", external_id=slug, title=" ".join((h.get("title") or "").split()),
               company=h.get("company") or "", company_country="",
               location=f"Remote - {where}" if remote else where, remote=remote, url=PAGE.format(slug=slug),
               description=text, posted_at=str(h.get("posted_at") or "")[:10],
               apply_url=h.get("apply_url") or "")


def search(web: Web, titles: list[str], cities: list[str], days: int = 7, pages: int = 2) -> tuple[list[Job], int]:
    """Jobs for the wanted titles in the home cities or remote from India. Returns (jobs, 0)."""
    places = [{"cities": ",".join(cities)}] if cities else []
    places.append({"work_mode": "remote", "countries": "in"})
    jobs: dict[str, Job] = {}
    for q in _queries(titles):
        for place in places:
            for page in range(pages):
                data = web.get(SEARCH, params={"q": q, "limit": LIMIT, "offset": page * LIMIT,
                                               "description_format": "text", "open_within_days": days,
                                               **place}, timeout=60).json()
                if ignored := (data.get("meta") or {}).get("ignored_params"):
                    raise ValueError(f"freehire ignored {ignored}: its API changed")
                hits = data.get("data") or []
                for h in hits:
                    if (j := _job(h)) and j.url not in jobs:
                        jobs[j.url] = j
                if len(hits) < LIMIT:
                    break
    return list(jobs.values()), 0
