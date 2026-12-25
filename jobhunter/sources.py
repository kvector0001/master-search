"""How each source did in the latest collect run, for the jobs page's "Sources" box.

A run notes one line per source (company sites, each remote board, Naukri, alert emails) as
ok / partial / failed with a short reason. Saved per person in DATA/<id>/output/sources.json and
merged by source, so a run that skips a source (say, without Naukri) keeps that source's last line.
"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from .config import Settings

OK, PARTIAL, FAILED = "ok", "partial", "failed"
ORDER = ["company sites", "himalayas", "weworkremotely", "remoteok", "jobicy", "workingnomads", "freehire", "employer links", "naukri", "recommended", "alert emails"]
NAMES = {"recommended": "Recommended (iimjobs, Hirist)", "company sites": "Company sites", "himalayas": "Himalayas", "weworkremotely": "We Work Remotely", "employer links": "Employer links",
         "remoteok": "Remote OK", "jobicy": "Jobicy", "workingnomads": "Working Nomads", "freehire": "freehire",
         "naukri": "Naukri", "alert emails": "Alert emails"}

_run: dict[str | None, dict[str, dict]] = {}   # candidate id (None = everyone) -> source -> line


def start() -> None:
    _run.clear()


def note(source: str, state: str, detail: str, who: str | None = None) -> None:
    _run.setdefault(who, {})[source] = {"state": state, "detail": detail,
                                        "at": datetime.now().strftime("%Y-%m-%d %H:%M")}


def path(settings: Settings, candidate_id: str) -> Path:
    return settings.output(candidate_id) / "sources.json"


def load(settings: Settings, candidate_id: str) -> dict:
    p = path(settings, candidate_id)
    try:
        return json.loads(p.read_text(encoding="utf-8")) if p.is_file() else {}
    except (OSError, ValueError):
        return {}


def save(settings: Settings, candidate_id: str) -> None:
    data = load(settings, candidate_id)
    data.update(_run.get(None, {}))
    data.update(_run.get(candidate_id, {}))
    p = path(settings, candidate_id)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, indent=1), encoding="utf-8")


def for_page(settings: Settings, candidate_id: str) -> list[dict]:
    data = load(settings, candidate_id)
    keys = [k for k in ORDER if k in data] + sorted(k for k in data if k not in ORDER)
    return [{"source": k, "name": NAMES.get(k, k), **data[k]} for k in keys]
