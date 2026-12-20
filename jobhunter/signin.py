"""Whether each person is still signed in to the job sites the tool uses (Naukri, iimjobs, Hirist).

The runs write what they saw here; the jobs page reads it and shows a red "signed out" bar with a
"Sign in again" button (on the laptop only). Nothing here signs in: the person always does that by
hand in their own Edge profile (decision D5). The file holds no passwords or cookies, only states.
"""
from __future__ import annotations

import json
from datetime import date
from pathlib import Path

from .config import Settings

SITES = {"naukri": "Naukri", "iimjobs": "iimjobs", "hirist": "Hirist"}
OK, SIGNED_OUT, NEVER = "ok", "signed out", "never signed in"


def path(settings: Settings, candidate_id: str) -> Path:
    return settings.output(candidate_id) / "signin.json"


def load(settings: Settings, candidate_id: str) -> dict:
    p = path(settings, candidate_id)
    try:
        return json.loads(p.read_text(encoding="utf-8")) if p.is_file() else {}
    except (OSError, ValueError):
        return {}


def record(settings: Settings, candidate_id: str, site: str, state: str, detail: str = "") -> None:
    """Note what a run saw for one site (the latest note wins)."""
    data = load(settings, candidate_id)
    data[site] = {"state": state, "on": date.today().isoformat(), "detail": detail}
    p = path(settings, candidate_id)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, indent=1), encoding="utf-8")


def is_sign_in_wall(why: str) -> bool:
    """A wall message whose page address is a login page: signed out (a CAPTCHA is something else)."""
    return "login" in why.lower()
