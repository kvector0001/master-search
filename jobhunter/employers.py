"""Employers to watch: firms that post remote jobs with the person's titles on the remote boards.

Every run, each board job whose title is one of the person's wanted titles (any location) counts
for its employer. For a new employer the tool looks for its careers page once - from the shared
config/careers_sites.csv, else from the website the ad names (never guessed from the name) - and
whether the tool can read it. The jobs page lists them as suggestions; adding one to the person's
2_target_companies.csv (by hand) makes the tool read that employer's own site every day.
Kept per person in DATA/<id>/output/employers.json (git-ignored).
"""
from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path

from . import company_site, rules
from .collectors import ats
from .config import Candidate, Settings

KEEP_DAYS = 45          # an employer with no matching job for this long drops off the list
RECHECK_DAYS = 30       # look for its careers page again after this
LOOKUPS_PER_RUN = 15    # careers-page lookups per run, to stay polite


def path(settings: Settings, candidate_id: str) -> Path:
    return settings.output(candidate_id) / "employers.json"


def load(settings: Settings, candidate_id: str) -> dict:
    p = path(settings, candidate_id)
    try:
        return json.loads(p.read_text(encoding="utf-8")) if p.is_file() else {}
    except (OSError, ValueError):
        return {}


def update(settings: Settings, web, c: Candidate, board_jobs: list[ats.Job], careers: dict[str, str],
           today: date | None = None) -> int:
    """Count today's matching board jobs per employer, look up new careers pages. Returns new employers."""
    today = today or date.today()
    data = load(settings, c.id)
    watched = {company_site._company_key(t.company) for t in c.watch_list}
    new = 0
    seen_today: dict[str, list[ats.Job]] = {}
    for j in board_jobs:
        key = company_site._company_key(j.company)
        if key and key not in watched and rules.match_role(j.title, c.prefs):
            seen_today.setdefault(key, []).append(j)
    for key, jobs in seen_today.items():
        e = data.get(key)
        if e is None:
            e = data[key] = {"company": jobs[0].company.strip(), "first_seen": today.isoformat(), "titles": {},
                             "website": "", "careers_url": "", "readable": "", "checked_on": ""}
            new += 1
        e["last_seen"] = today.isoformat()
        for j in jobs:
            e["titles"][j.url] = {"title": j.title, "where": j.location, "source": j.source, "on": today.isoformat()}
            e["website"] = e["website"] or company_site.from_ad(j.description)[1]
    # Forget old job links and employers not seen for a long time.
    cutoff = (today - timedelta(days=KEEP_DAYS)).isoformat()
    for key in list(data):
        data[key]["titles"] = {u: t for u, t in data[key]["titles"].items() if t["on"] >= cutoff}
        if not data[key]["titles"]:
            del data[key]
    # Careers page and whether the tool can read it, for a few employers per run.
    stale = (today - timedelta(days=RECHECK_DAYS)).isoformat()
    todo = sorted((k for k, e in data.items() if not e["readable"] and (e["checked_on"] or "") < stale),
                  key=lambda k: -len(data[k]["titles"]))[:LOOKUPS_PER_RUN]
    for key in todo:
        e = data[key]
        e["checked_on"] = today.isoformat()
        try:
            e["careers_url"] = careers.get(key) or (company_site.careers_page(web, e["website"]) if e["website"] else "")
            if e["careers_url"]:
                e["readable"] = ats.detect(web, e["careers_url"])[0]
        except Exception as err:  # unreadable site, blocked, no reader: stays a suggestion to check by hand
            e["readable"] = ""
            e["note"] = f"{type(err).__name__}: {str(err)[:80]}"
    p = path(settings, c.id)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
    return new


def for_page(settings: Settings, candidate_id: str) -> list[dict]:
    rows = []
    for e in load(settings, candidate_id).values():
        titles = sorted(e["titles"].values(), key=lambda t: t["on"], reverse=True)
        rows.append({"company": e["company"], "jobs": len(titles), "last_seen": e.get("last_seen", ""),
                     "titles": [t["title"] for t in titles[:3]], "where": titles[0]["where"] if titles else "",
                     "careers_url": e.get("careers_url", ""), "readable": e.get("readable", ""),
                     "website": e.get("website", "")})
    return sorted(rows, key=lambda r: (not r["readable"], -r["jobs"], r["company"].casefold()))
