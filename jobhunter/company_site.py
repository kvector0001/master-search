"""The same job on the employer's own site, for jobs found on boards that charge to apply.

We Work Remotely asks for a paid plan before it shows where to apply, but its feed names the
company's website and often the "Application Link" itself. For a board job that passes the filters:
  1. the ad's own "Application Link" on the company's site, if it has one;
  2. else the company's website (only the website the ad names - never a guess from the company
     name) -> its careers page -> the hiring system behind it (Greenhouse, Lever, Workday...) ->
     a job there with the same title.
Each job is looked up once (kept in the ad cache), politely, through the same Web client as the
company sites (robots.txt obeyed, a blocked host is left alone for the run).
"""
from __future__ import annotations

import html
import re
import sqlite3
from datetime import date, timedelta
from urllib.parse import urljoin, urlsplit

from .collectors import ats
from .config import TargetCompany

BOARDS = {"weworkremotely", "himalayas", "remoteok", "jobicy", "workingnomads", "freehire", "linkedin", "instahyre", "indeed", "glassdoor"}          # boards whose own page is not the employer's
BOARD_HOSTS = ("weworkremotely.com", "himalayas.app", "remoteok.com", "jobicy.com", "workingnomads.com", "freehire.me")
RETRY_AFTER_DAYS = 14                              # look again for a job not found the first time
_LINK = r"\s*:?\s*(https?://[^\s<>\"']+)"


def _clean_url(u: str) -> str:
    return u.rstrip(").,;")


def _off_board(u: str) -> bool:
    return bool(u) and not any(h in (urlsplit(u).hostname or "") for h in BOARD_HOSTS)


def from_ad(text: str) -> tuple[str, str]:
    """(application link, company website) named in a board ad's text; '' when not there."""
    text = html.unescape(text or "")
    apply = re.search(r"Application Link" + _LINK, text, re.I)
    site = re.search(r"(?<![\w ])URL" + _LINK, text)
    apply_url = _clean_url(apply.group(1)) if apply else ""
    return (apply_url if _off_board(apply_url) else "",
            _clean_url(site.group(1)) if site and _off_board(site.group(1)) else "")


def _words(title: str) -> frozenset[str]:
    return frozenset(w for w in re.findall(r"[a-z0-9+#]+", title.lower()) if w not in {"remote", "the", "a", "-"})


def same_title(a: str, b: str) -> bool:
    return bool(_words(a)) and _words(a) == _words(b)


CAREERS_WORDS = re.compile(r"careers?|jobs|join[- ]us|work[- ]with[- ]us|open[- ]positions|hiring", re.I)


def careers_page(web, website: str) -> str:
    """The careers page linked from the company's home page (or a hiring-system link on it)."""
    page = web.get(website)
    text = html.unescape(page.text)
    if found := ats._match(text):           # the home page already links the hiring system
        return re.search(r"https?://" + dict(ats.PATTERNS)[found[0]], text).group(0)
    for href, label in re.findall(r"<a[^>]+href=[\"']([^\"'#]+)[\"'][^>]*>(.*?)</a>", text, re.I | re.S):
        label = re.sub(r"<[^>]+>", " ", label)
        if CAREERS_WORDS.search(label) or CAREERS_WORDS.search(urlsplit(href).path):
            return urljoin(str(page.url), href)
    return ""


def find_on_site(web, company: str, website: str, title: str, careers: str = "") -> str:
    """The posting with the same title in the company's hiring system, or ''.

    careers: the careers page when already known (the shared list config/careers_sites.csv).
    """
    careers = careers or careers_page(web, website)
    if not careers:
        return ""
    target = TargetCompany(company=company, careers_url=careers)
    query = ats.Query(max_pages=3, wanted_title=lambda t: same_title(t, title))
    result = ats.collect(web, target, query)
    return next((j.url for j in result.jobs if same_title(j.title, title)), "")


def known_careers(root) -> dict[str, str]:
    """company (lower case) -> careers page, from the shared, hand-checked config/careers_sites.csv."""
    import csv
    path = root / "config" / "careers_sites.csv"
    if not path.is_file():
        return {}
    with path.open(encoding="utf-8-sig", newline="") as f:
        return {r["company"].casefold().strip(): r["careers_url"] for r in csv.DictReader(f) if r.get("careers_url")}


def _company_key(name: str) -> str:
    """'Rubrik Job Board' (a hiring system's default board name) -> 'rubrik'."""
    return re.sub(r"\s+(job board|careers|jobs)$", "", name.casefold().strip())


def fill(web, db: sqlite3.Connection, jobs: list, errors=(Exception,), careers: dict | None = None) -> int:
    """Set job.apply_url for board jobs, from the ad or the company's site. Returns how many found."""
    careers = careers or {}
    db.execute("CREATE TABLE IF NOT EXISTS company_link (url TEXT PRIMARY KEY, found TEXT, checked_on TEXT)")
    known = {u: (f, d) for u, f, d in db.execute("SELECT url, found, checked_on FROM company_link")}
    stale = (date.today() - timedelta(days=RETRY_AFTER_DAYS)).isoformat()
    found = 0
    for j in jobs:
        if j.source not in BOARDS:
            continue
        link, site = from_ad(j.description)
        j.apply_url = j.apply_url or link
        j.company_site = j.company_site or site
        if j.apply_url:
            found += 1
            continue
        if j.url in known and (known[j.url][0] or known[j.url][1] >= stale):
            j.apply_url = known[j.url][0]
            found += bool(j.apply_url)
            continue
        listed = careers.get(_company_key(j.company), "")
        if not j.company_site and not listed:
            continue
        try:
            j.apply_url = find_on_site(web, j.company, j.company_site, j.title, listed)
        except errors:
            j.apply_url = ""
        with db:
            db.execute("INSERT OR REPLACE INTO company_link VALUES (?, ?, ?)",
                       (j.url, j.apply_url, date.today().isoformat()))
        found += bool(j.apply_url)
    return found
