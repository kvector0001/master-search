"""Checks on title, location and employer that need no ad text. See score.py for the rest.
"""
from __future__ import annotations

import re

from .collectors.ats import COUNTRY, Job
from .config import Preferences

CITY_NAMES = {"bengaluru": ["bengaluru", "bangalore"], "gurugram": ["gurugram", "gurgaon"],
              "mumbai": ["mumbai", "bombay"], "chennai": ["chennai", "madras"]}
SHORT_FORMS = {"sr": "senior", "mgr": "manager", "dir": "director", "vp": "vice president",
               "svp": "senior vice president", "avp": "assistant vice president",
               "bi": "business intelligence", "engg": "engineering", "mgmt": "management"}
FILLER = {"of", "the", "and", "for", "in", "a"}


def words(text: str) -> set[str]:
    found = re.findall(r"[a-z0-9+#]+", text.lower())
    return {w for f in found for w in SHORT_FORMS.get(f, f).split()} - FILLER


def match_role(title: str, prefs: Preferences) -> tuple[str, str] | None:
    """(role family, wanted title) when every word of a wanted title is in the job title."""
    have = words(title)
    hits = [(len(words(t)), family, t) for family, role in prefs.roles.items()
            for t in role.titles if words(t) <= have]
    return max(hits)[1:] if hits else None  # the most specific wanted title


def _mentions(text: str, names) -> bool:
    return any(re.search(rf"\b{re.escape(n)}\b", text, re.I) for n in names)


INDIAN_CITIES = ["Mumbai", "Pune", "Hyderabad", "Chennai", "Delhi", "New Delhi", "Gurgaon", "Gurugram",
                 "Noida", "Kolkata", "Ahmedabad", "Kochi", "Jaipur", "Chandigarh", "Indore", "Coimbatore"]


def location_bucket(job: Job, prefs: Preferences) -> str | None:
    """A label for the sheet, or None when the job is somewhere the candidate won't go."""
    remote_word = re.search(r"\bremote\b", job.location, re.I) and not re.search(r"hybrid|office|on-?site",
                                                                               job.location, re.I)
    if prefs.location.remote and job.remote and remote_word:
        # "Remote, Bengaluru" / "Remote - India" is remote work; "Pune (Remote)" may need visits.
        if _mentions(job.location, [COUNTRY]) or any(
                _mentions(job.location, CITY_NAMES.get(a.city, [a.city])) for a in prefs.location.near_home):
            return "remote"
        if _mentions(job.location, INDIAN_CITIES):
            return "check location"
    for area in prefs.location.near_home:
        if _mentions(job.location, CITY_NAMES.get(area.city, [area.city])):
            if _mentions(job.location, area.reject_areas):
                continue
            if _mentions(job.location, area.accept_areas):
                return f"{area.city} near home"
            if area.other_in_city == "accept":
                return area.city
            if area.other_in_city == "flag_for_review":
                return "check location"
    if prefs.location.remote and job.remote:
        if _mentions(job.location, [COUNTRY]):
            return "remote"
        # "Remote" with no place named might include India; "Remote, Dubai" does not.
        if not words(job.location) - {"remote", "virtual", "anywhere", "global", "worldwide", "world"}:
            return "check location"
    if words(job.location) == {COUNTRY.lower()}:
        return "check location"  # only "India": may be remote or any city
    return None


def excluded(job: Job, prefs: Preferences) -> bool:
    """Also when spaces or punctuation differ: "AcmeBank", "Acme. Bank" for "Acme Bank" (22 Dec 2026)."""
    squash = lambda t: re.sub(r"[^a-z0-9]", "", t.casefold())
    return _mentions(job.company, prefs.companies.exclude_companies) or any(
        squash(n) and squash(n) in squash(job.company) for n in prefs.companies.exclude_companies)
