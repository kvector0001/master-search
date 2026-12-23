"""The same job somewhere readable, for jobs whose ad the tool cannot read: boards that block bots
(Glassdoor, Indeed) and, since 22 Dec 2026, boards the tool must not open (LinkedIn, Instahyre),
whose jobs come only from alert emails.

Their alert emails give only title, company and place, and their pages cannot be opened by a
script, so the job cannot be scored on skills. Two ways to a full ad (21 Dec 2026):
  1. a copy already collected from another source (Naukri, LinkedIn, Hirist, a company site...):
     same company, same title words -> its ad text and link;
  2. DATA/second_links.csv, filled by hand or by a one-off web search: the copy's link, or the
     company's hiring-system board (Greenhouse, Workday...), where the tool then finds the posting
     with the same title and reads it through the usual feed (robots.txt obeyed);
  3. freehire.me, a job aggregator with a public JSON API that invites scripts (no key, free for
     personal use): one search per job, company + title, full ad in the answer. Found or not, the
     answer is kept in second_links.csv and asked again only after RETRY_DAYS.
The board's own link stays the main link; the copy is shown as a second link ("Also on ...").
"""
from __future__ import annotations

import csv
import re
import sqlite3
from datetime import date, timedelta
from pathlib import Path

from .collectors import ats
from .company_site import same_title
from .config import TargetCompany

BLOCKED = {"glassdoor", "indeed"}          # boards a script cannot open
NO_AD = BLOCKED | {"linkedin", "instahyre"}  # jobs known from alert emails only: look for a copy
FILE = "second_links.csv"                  # in DATA\ (git-ignored)
FREEHIRE = "https://freehire.me/api/v1/agent/jobs/search"
RETRY_DAYS = 7
COLUMNS = ["job_url", "company", "title", "also_url", "careers_url", "where", "note", "checked_on"]
_FIRM_TAIL = re.compile(r"\b(pvt|private|ltd|limited|inc|llc|plc|corp|corporation|india|technologies|"
                        r"technology|solutions|services|systems|global|group|co)\b\.?")
_FILLER = {"remote", "the", "a", "an", "and", "of", "senior", "sr", "india", "bengaluru", "bangalore"}


def firm(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", _FIRM_TAIL.sub("", (name or "").casefold()))


def words(title: str) -> frozenset[str]:
    return frozenset(w for w in re.findall(r"[a-z0-9+#]+", (title or "").casefold()) if w not in _FILLER)


def twin(a: str, b: str) -> bool:
    """Same job title, allowing one extra word on either side ('Principal Architect' / 'Principal
    Architect - Payments' is not enough: at least 2 words must be shared and at most 1 differ)."""
    wa, wb = words(a), words(b)
    return len(wa & wb) >= 2 and len(wa ^ wb) <= 1


def same_job(a: str, b: str) -> bool:
    """For applying, err on the safe side: one title's words inside the other's is the same job
    ('Senior Engineering Manager' on Hirist and '... - Billing Platform' on iimjobs). 23 Dec 2026."""
    wa, wb = words(a), words(b)
    return len(wa & wb) >= 2 and (wa <= wb or wb <= wa or twin(a, b))


def load(root: Path) -> list[dict]:
    path = root / "DATA" / FILE
    if not path.is_file():
        return []
    with path.open(encoding="utf-8-sig", newline="") as f:
        return [{k: (r.get(k) or "").strip() for k in COLUMNS} for r in csv.DictReader(f) if r.get("job_url")]


def save(root: Path, rows: list[dict]) -> None:
    with (root / "DATA" / FILE).open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, COLUMNS, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)


def _where(url: str) -> str:
    if found := ats._match(url):
        return "company site"
    host = re.sub(r"^www\.", "", re.sub(r"^https?://([^/]+).*", r"\1", url))
    return {"naukri.com": "Naukri", "linkedin.com": "LinkedIn", "in.linkedin.com": "LinkedIn",
            "hirist.tech": "Hirist", "iimjobs.com": "iimjobs"}.get(host, host)


def resolve(web, db: sqlite3.Connection, root: Path, errors=(Exception,)) -> int:
    """For rows that name a hiring-system board but no posting yet: find the posting with the same
    title (only when exactly one matches) and keep its ad text in the ad cache, under the blocked
    board's link, so scoring uses it. Returns how many ads were read."""
    rows = load(root)
    known = {u for (u,) in db.execute("SELECT url FROM ad WHERE length(text) >= 600")}
    read = 0
    for r in rows:
        if r["job_url"] in known or not (r["careers_url"] or r["also_url"]):
            continue
        board = r["careers_url"] or r["also_url"]
        if not ats._match(board):
            continue                                   # not a feed the tool reads: link only
        try:
            result = ats.collect(web, TargetCompany(company=r["company"], careers_url=board),
                                 ats.Query(max_pages=5, wanted_title=lambda t: twin(t, r["title"])))
        except errors as e:
            r["note"] = f"board not read ({type(e).__name__})"
            r["checked_on"] = date.today().isoformat()
            continue
        hits = [j for j in result.jobs if same_title(j.title, r["title"]) or twin(j.title, r["title"])]
        if r["also_url"] and r["also_url"] != board:
            hits = [j for j in hits if j.url.rstrip("/") == r["also_url"].rstrip("/")] or hits
        r["checked_on"] = date.today().isoformat()
        if len(hits) != 1:
            r["note"] = f"{len(hits)} postings with this title on the board" if hits else "not on the board now"
            continue
        j = hits[0]
        text = j.description
        if not text:
            try:
                text = ats.ad_text(web, j)
            except errors:
                text = ""
        r["also_url"], r["where"], r["note"] = j.url, "company site", "ad read" if text else "ad not readable"
        if text:
            read += 1
            with db:
                db.execute("INSERT OR REPLACE INTO ad VALUES (?, ?, ?)",
                           (r["job_url"], text, date.today().isoformat()))
    save(root, rows)
    return read


def attach(jobs: list, pool: list[tuple[str, str, str, str]], root: Path) -> int:
    """Give blocked-board jobs their copy: (link, where) from DATA/second_links.csv, else a twin in
    pool = [(company, title, url, ad text)] from other sources. Fills job.also_url / also_where and,
    when the job has no ad, the twin's ad text. Returns how many got a copy."""
    links = {r["job_url"]: r for r in load(root)}
    by_firm: dict[str, list] = {}
    for company, title, url, text in pool:
        by_firm.setdefault(firm(company), []).append((title, url, text))
    n = 0
    for j in jobs:
        if j.source not in NO_AD:
            continue
        row = links.get(j.url)
        if row and row["also_url"]:
            j.also_url, j.also_where = row["also_url"], row["where"] or _where(row["also_url"])
            n += 1
            continue
        same = [(u, t) for title, u, t in by_firm.get(firm(j.company), [])
                if u != j.url and twin(title, j.title)]
        if same:
            u, t = max(same, key=lambda x: len(x[1] or ""))
            j.also_url, j.also_where = u, _where(u)
            if len(j.description or "") < 600 and len(t or "") >= 600:
                j.description = t
            n += 1
    return n


def _freehire(web, company: str, title: str) -> tuple[str, str, str]:
    """(link to the posting on freehire, full ad text, note) for the same job, or ('', '', why)."""
    data = web.get(FREEHIRE, params={"q": f"{title} {company}", "limit": 20,
                                      "description_format": "text"}).json().get("data") or []
    hits = [h for h in data if firm(h.get("company", "")) == firm(company) and twin(h.get("title", ""), title)]
    if not hits:
        return "", "", "not on freehire"
    hits.sort(key=lambda h: (h.get("reality") or {}).get("class") != "fresh")
    h = hits[0]
    note = "ad read from freehire" + (f" ({len(hits)} similar postings, the newest used)" if len(hits) > 1 else "")
    return f"https://freehire.me/jobs/{h['public_slug']}", (h.get("description") or "").strip(), note


def look_up(web, db: sqlite3.Connection, root: Path, jobs: list, errors=(Exception,)) -> int:
    """Jobs with no readable ad and no copy yet: search freehire once (again after RETRY_DAYS). The ad
    goes to the ad cache under the blocked board's link; the copy's link to second_links.csv."""
    rows = load(root)
    by_url = {r["job_url"]: r for r in rows}
    have = {u for (u,) in db.execute("SELECT url FROM ad WHERE length(text) >= 600")}
    stale = (date.today() - timedelta(days=RETRY_DAYS)).isoformat()
    found = 0
    for j in jobs:
        if j.source not in NO_AD or j.url in have or len(j.description or "") >= 600:
            continue
        r = by_url.get(j.url)
        if r and (r["careers_url"] or r["checked_on"] >= stale):
            continue                    # a board to read (resolve), or asked freehire lately
        try:
            link, text, note = _freehire(web, j.company, j.title)
        except errors as e:
            print(f"  freehire not read ({type(e).__name__}); trying again next run", flush=True)
            break
        if r is None:
            r = by_url[j.url] = {k: "" for k in COLUMNS} | {"job_url": j.url, "company": j.company, "title": j.title}
            rows.append(r)
        r["checked_on"] = date.today().isoformat()
        if r["also_url"] and r["also_url"] != link:     # a link given by hand stays the second link
            r["note"] = "; ".join(filter(None, [r["note"], note]))
        else:
            r.update(also_url=link, where="freehire" if link else "", note=note)
        if link and len(text) >= 600:
            found += 1
            with db:
                db.execute("INSERT OR REPLACE INTO ad VALUES (?, ?, ?)", (j.url, text, date.today().isoformat()))
    save(root, rows)
    return found
