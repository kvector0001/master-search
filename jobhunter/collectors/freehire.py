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


def _company_queries(companies: list[str]) -> list[str]:
    clean = sorted({" ".join(re.sub(r'["()]', " ", c).split()) for c in companies if c.strip()})
    return [" OR ".join(f'"{c}"' for c in clean[i:i + PER_QUERY]) for i in range(0, len(clean), PER_QUERY)]


def search(web: Web, titles: list[str], cities: list[str], days: int = 14, pages: int = 2,
           companies: list[str] = ()) -> tuple[list[Job], int]:
    """Jobs for the wanted titles, and every job of the watched companies (22 Dec 2026), in the home
    cities or remote from India. Free use allows 300 requests a minute and no daily cap: a 30-day
    search is about 100 requests. Returns (jobs, 0)."""
    places = [{"cities": ",".join(cities)}] if cities else []
    places.append({"work_mode": "remote", "countries": "in"})
    jobs: dict[str, Job] = {}
    asks = [({"q": q}, pages) for q in _queries(titles)]
    asks += [({"q": q, "q_fields": "company"}, 1) for q in _company_queries(list(companies))]
    for ask, pages in asks:
        for place in places:
            for page in range(pages):
                data = web.get(SEARCH, params={**ask, "limit": LIMIT, "offset": page * LIMIT,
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


def fit_bands(web: Web, key: str, cities: list[str], days: int = 30, bands=(75, 50), pages: int = 5) -> dict[str, dict]:
    """freehire's own skills fit for the signed-in person (22 Dec 2026): slug -> {band, title, company}.

    freehire gives no fit number per job; with the person's key it ranks jobs by how much of their
    skills tags the profile covers and keeps those at or above `min_skill_match`. Asking at each band
    (75%, 50%) and keeping the highest band a job reaches gives "freehire fit 75%+" / "50%+". Only the
    top of its ranking is read (its depth bound), so a job missing here may still fit."""
    auth = {"Authorization": f"Bearer {key}"}
    places = [{"cities": ",".join(cities)}] if cities else []
    places.append({"work_mode": "remote", "countries": "in"})
    out: dict[str, dict] = {}
    for band in sorted(bands, reverse=True):
        for place in places:
            for page in range(pages):
                data = web.get(SEARCH.replace("/agent/", "/"), headers=auth, timeout=60, params={
                    "sort": "match", "min_skill_match": band, "limit": LIMIT, "offset": page * LIMIT,
                    "open_within_days": days, **place}).json()
                if ignored := (data.get("meta") or {}).get("ignored_params"):
                    raise ValueError(f"freehire ignored {ignored}: are skills saved in the profile?")
                hits = data.get("data") or []
                for h in hits:
                    if h.get("public_slug") and h["public_slug"] not in out:
                        out[h["public_slug"]] = {"band": band, "title": h.get("title", ""), "company": h.get("company", "")}
                if len(hits) < LIMIT:
                    break
    return out
