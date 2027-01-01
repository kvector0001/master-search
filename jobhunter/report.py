"""One HTML page per candidate with every job found so far: open links fast, mark Applied / Skip.

Built from the daily jobs_<date>.csv and dropped_<date>.csv files in the candidate's output folder,
so it needs no database and no Google Sheet. Marks and notes are kept in the browser (localStorage)
and can be exported as CSV, which Google Sheets can import.
"""
from __future__ import annotations

import csv
import json
import re
from datetime import datetime
from pathlib import Path

from .config import Candidate, Settings
from .rules import words

GONE_AFTER = 2      # later reads of the same site without the job -> "might be closed"
FILE = re.compile(r"^(jobs|dropped)_(\d{4}-\d{2}-\d{2})\.csv$")


def _clean(value: str) -> str:
    # The CSV writer puts a ' before = + - @ so Excel does not run them; take it off again.
    return value[1:] if value[:2] in ("'=", "'+", "'-", "'@") else value


def load_rows(folder: Path) -> list[dict]:
    """All jobs from all days; a link seen on several days keeps its first date, newest details."""
    rows: dict[str, dict] = {}
    read_on: dict[str, set[str]] = {}       # day -> sources that gave any job that day
    files = sorted((m.group(2), m.group(1), p) for p in folder.glob("*.csv") if (m := FILE.match(p.name)))
    for day, kind, path in files:
        with path.open(encoding="utf-8-sig", newline="") as f:
            for r in csv.DictReader(f):
                r = {k: _clean(v or "") for k, v in r.items() if k}
                url = r.get("url", "")
                if not url:
                    continue
                first = rows.get(url, {}).get("date_found") or r.get("date_found") or day
                r["dropped"] = kind == "dropped"  # the most recent run's verdict wins
                r["date_found"] = first
                r["last_seen"] = day
                rows[url] = r
                read_on.setdefault(day, set()).add(r.get("source", ""))
    # Might be closed: its site was read on GONE_AFTER later days and it was not there.
    for r in rows.values():
        misses = [d for d in sorted(read_on) if d > r["last_seen"] and r.get("source", "") in read_on[d]]
        r["gone"] = r["last_seen"] if len(misses) >= GONE_AFTER else ""
    # The same job from two sources (company site and a board) is shown once: the listed,
    # most recently seen, best-scoring copy wins.
    best: dict[tuple, dict] = {}
    for r in rows.values():
        key = (r.get("company", "").casefold().strip(), frozenset(words(r.get("title", ""))))
        old = best.get(key)
        rank = lambda x: (not x["dropped"], x["last_seen"], _int(x.get("score")))
        if old is None or rank(r) > rank(old):
            best[key] = r
    return sorted(best.values(), key=lambda r: (r["dropped"], -_int(r.get("score")), r["date_found"]))


def _int(v) -> int:
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return 0


def _criteria(c) -> dict:
    """What the search looks for, in plain words, for the top of the page."""
    p = getattr(c, "prefs", None)
    try:
        loc = p.location
        places = (["Fully remote from India"] if loc.remote else []) + [
            (f"{n.city.title()}: " + (", ".join(n.accept_areas[:8]) + (" and nearby" if n.accept_areas else "")
                                     if n.accept_areas else "any area"))
            for n in loc.near_home]
        s = p.seniority
        years = f"{s.min_years_required}-{s.max_years_required} years asked in the ad"
        if s.min_years_open_ended:
            years += f' ("{s.min_years_open_ended}+ years" also kept)'
        return {
            "roles": [{"name": k.replace("_", " ").capitalize(), "titles": r.titles, "cv": Path(r.cv).stem}
                      for k, r in p.roles.items()],
            "places": places, "years": years, "languages": " / ".join(p.languages),
            "excluded": list(p.companies.exclude_companies),
            "min_score": p.apply.min_score_to_list,
            "min_ctc": p.compensation.min_ctc_inr_lpa,
            "bonus": [f"{g.id.replace('_', ' ')} (+{g.points})" for g in p.good_to_have],
        }
    except AttributeError:
        return {}


def _companies(settings, c) -> list[dict]:
    """Every watch-list company and what happened the last time it was read."""
    try:
        from .checks import Checks
        book = Checks(settings.company_checks)
    except (AttributeError, ImportError):
        return []
    out = []
    for t in c.watch_list:
        st = book.get(t.company.casefold())
        out.append({"company": t.company, "country": t.country,
                    "outcome": st.outcome if st else "not read yet",
                    "detail": st.detail if st else "",
                    "last": st.last_read.isoformat() if st else "",
                    "next": st.next_read.isoformat() if st else ""})
    book.close()
    return out


def _page_filters(c) -> list[dict]:
    """The person's own quick filters, with "x% above expected pay" turned into a figure."""
    out = []
    comp = getattr(getattr(c, "prefs", None), "compensation", None)
    for f in getattr(getattr(c, "prefs", None), "page_filters", []):
        d = f.model_dump(exclude_defaults=True)
        if f.pay_above_expected_pct is not None:
            base = comp and (comp.expected_ctc_inr_lpa or comp.min_ctc_inr_lpa)
            if not base:
                continue        # no expected pay to work from
            d["min_pay_lpa"] = max(d.get("min_pay_lpa") or 0, round(base * (1 + f.pay_above_expected_pct / 100), 1))
            d.pop("pay_above_expected_pct")
        out.append(d)
    return out


def write(settings: Settings, c: Candidate) -> Path:
    path = settings.output(c.id) / "jobs.html"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(build(settings, c), encoding="utf-8")
    if top := top_not_applied(settings, c):
        print(f"  ⚠ {c.id}: {len(top)} job(s) scored {TOP}+ not applied yet (as far as the tool knows): "
              + "; ".join(f"{r['score']} {r['title']} | {r['company']}" for r in top[:5]) + (" ..." if len(top) > 5 else ""))
    return path


def _same_as_applied(rows: list[dict], log) -> None:
    """The same job on another site as one already applied to (same firm, overlapping title) shows
    as applied too, so it is neither applied to again nor flagged as open (23 Dec 2026)."""
    from . import copies
    sent = [(copies.firm(d["company"]), d["title"], d) for d in log if d["status"] == "Applied"]
    for r in rows:
        if r.get("tool_status"):
            continue
        hit = next((d for f, t, d in sent if f == copies.firm(r["company"]) and copies.same_job(t, r["title"])), None)
        if hit:
            r["tool_status"], r["tool_on"] = "Applied", hit["on"]
            r["tool_detail"] = f"already applied: same job on {hit['site'].title() or 'another site'}"


TOP = 85    # 23 Dec 2026: the best matches are checked every day; one not applied yet is a warning


def top_not_applied(settings: Settings, c: Candidate) -> list[dict]:
    """Listed jobs scoring TOP+ with no 'Applied' in applied.csv (marks made only in a browser are not seen here)."""
    from .apply_jobs import read_log
    folder = settings.output(c.id)
    done = {r["url"] for r in read_log(folder / "applied.csv") if r["status"] == "Applied"}
    log = read_log(folder / "applied.csv")
    rows = [r for r in load_rows(folder) if not r.get("dropped") and int(r["score"] or 0) >= TOP]
    for r in rows:
        if r["url"] in done:
            r["tool_status"] = "Applied"
    _same_as_applied(rows, log)
    from . import applied_sheet
    sheet = applied_sheet.load(settings, c.id)
    return [r for r in rows if r.get("tool_status") != "Applied"
            and not applied_sheet.has(sheet, r["url"], r.get("company", ""), r.get("title", ""))]


def build(settings: Settings, c: Candidate, public: bool = False) -> str:
    """The page as text. public=True is the copy for the encrypted phone site: the candidate id
    instead of the full name, and no apply buttons or apply-list key (applying stays on the laptop)."""
    folder = settings.output(c.id)
    rows = load_rows(folder)
    # What the Naukri apply runner did with each job (applied.csv); the latest entry wins.
    from .apply_jobs import page_key, read_log
    done = {r["url"]: r for r in read_log(folder / "applied.csv")}
    for r in rows:
        if r["url"] in done:
            d = done[r["url"]]
            r["tool_status"], r["tool_on"], r["tool_detail"] = d["status"], d["on"], d["detail"]
    _same_as_applied(rows, done.values())
    # freehire's own skills fit (fitcheck command, 22 Dec 2026): "75" or "50" = 75%+ / 50%+.
    fit_path = folder / "freehire_fit.csv"
    if fit_path.is_file():
        with fit_path.open(encoding="utf-8-sig", newline="") as f:
            fit = {x["url"]: x for x in csv.DictReader(f)}
        for r in rows:
            if r["url"] in fit:
                r["fh_fit"], r["fh_url"] = fit[r["url"]]["fit_band"], fit[r["url"]]["freehire_url"]
    # The Applied Jobs sheet is the record of applied jobs (25 Dec 2026): a job in it is applied.
    from . import applied_sheet
    sheet = applied_sheet.load(settings, c.id)
    for r in rows:
        if r.get("tool_status") == "Applied":
            continue
        hit = applied_sheet.has(sheet, r["url"], r.get("company", ""), r.get("title", ""))
        if hit:
            r["tool_status"], r["tool_on"] = "Applied", hit.get("applied on", "")
            r["tool_detail"] = "applied by you (" + (hit.get("recorded from") or "sheet") + ")" \
                if hit.get("how") in ("you", "") else f"applied ({hit.get('how')})"
    # Skips saved on the laptop page (serve.py, 25 Dec 2026).
    skips_file = folder / "skipped.json"
    if skips_file.is_file():
        try:
            skips = json.loads(skips_file.read_text(encoding="utf-8"))
        except ValueError:
            skips = {}
        for r in rows:
            if r["url"] in skips:
                r["skip_saved"] = skips[r["url"]]
    # Preferred companies (24 Dec 2026): the watch list plus preferred_companies, matched by plain
    # firm name ("Tata Communications Ltd" = "Tata Communications"), never by a part of a name.
    pref = {_firm(n) for n in [t.company for t in getattr(c, "watch_list", [])] + list(getattr(c.prefs, "preferred_companies", []))}
    for r in rows:
        if _firm(r.get("company", "")) in pref:
            r["pref"] = True
    data = {"candidate": c.id, "name": c.id.removesuffix("-MS"),   # PR, Vector: no real names on any page (22 Dec 2026)
            "built": datetime.now().strftime("%d %b %Y, %H:%M"),
            "latest": max((r["last_seen"] for r in rows), default=""), "rows": rows,
            # Days the tool ran, newest first, for the "When found" filter.
            "runs": sorted({m.group(2) for p in folder.glob("*.csv") if (m := FILE.match(p.name))}, reverse=True),
            "criteria": _criteria(c), "companies": _companies(settings, c),
            "naukri": "naukri" in getattr(getattr(c.prefs, "apply", None), "auto_apply_on", []),
            "autoapply": [s for s in getattr(getattr(c.prefs, "apply", None), "auto_apply_on", [])
                          if s in ("naukri", "iimjobs", "hirist")],
            "key": "" if public else page_key(settings, c.id),
            "cap": getattr(getattr(c.prefs, "apply", None), "daily_apply_cap", 15)}
    # Home point for the page's route links (the phone copy is PIN-encrypted, never plain).
    home = next((a for a in getattr(getattr(c.prefs, "location", None), "near_home", [])
                 if a.home_lat is not None and a.home_lon is not None), None)
    data["home"] = {"city": home.city.title(), "at": f"{home.home_lat},{home.home_lon}"} if home else None
    data["filters"] = _page_filters(c)
    from . import signin
    data["signin"] = {s: {**v, "name": signin.SITES.get(s, s)} for s, v in signin.load(settings, c.id).items()
                      if s in signin.SITES}
    from . import sources
    data["sources"] = sources.for_page(settings, c.id)
    from . import employers
    data["employers"] = employers.for_page(settings, c.id)
    data["applied_sheet"] = [{k: d.get(k, "") for k in ("applied on", "status", "status on", "score", "title", "company",
                                                         "site", "link", "how", "recorded from")} for d in sheet]
    rp = applied_sheet.replies_path(settings, c.id)
    try:
        data["replies"] = json.loads(rp.read_text(encoding="utf-8")) if rp.is_file() else []
    except ValueError:
        data["replies"] = []
    from . import naukri_profile
    try:
        data["profile_refresh"] = naukri_profile.tracker(settings, c)
    except (OSError, ValueError, KeyError):
        data["profile_refresh"] = {}
    data["local"] = not public   # the laptop copy can open the sign-in window; the phone copy cannot
    if public:
        data["autoapply"] = []
    # "<" escaped so no job text can close the <script> tag.
    blob = json.dumps(data, ensure_ascii=False).replace("<", "\\u003c")
    return PAGE.replace("__TITLE__", f"Job shortlist - {c.id}").replace("__DATA__", blob)


def _firm(name: str) -> str:
    from .copies import firm
    return firm(re.sub(r"\band\b|&", " ", name or "", flags=re.I))


PAGE = (Path(__file__).parent / "report_page.html").read_text(encoding="utf-8")
