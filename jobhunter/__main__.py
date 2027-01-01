"""Command line: python -m jobhunter check|setup-sheet|collect|report [candidate]"""
from __future__ import annotations

import argparse
import csv
import re
import sqlite3
import sys
from datetime import date

import httpx

from . import checks, company_site, copies, cvmatch, employers, extract, report, rules, score, sheet, signin, sources
import xml.etree.ElementTree as ET
from pathlib import Path

from .collectors import ats, freehire, remote_boards
from .config import (ROOT, Candidate, ConfigError, Settings, in_onedrive,
                     load_active_candidates, load_candidate, load_settings, open_todos)
from .web import Blocked, Web


def _print_candidate(c: Candidate) -> None:
    p = c.prefs
    places = (["remote"] if p.location.remote else []) + [
        f"{n.city.title()} ({len(n.accept_areas)} named areas; elsewhere: {n.other_in_city})"
        for n in p.location.near_home]
    print(f"\n{c.id} - {p.candidate.full_name}")
    print(f"  Where:        {'; '.join(places)}")
    for name, role in p.roles.items():
        print(f"  Role:         {name} ({len(role.titles)} titles) -> {role.cv}")
    print(f"  Languages:    {', '.join(p.languages)} only")
    print(f"  Must have:    {', '.join(r.id for r in p.must_have)}")
    print(f"  Good to have: {', '.join(f'{r.id} +{r.points}' for r in p.good_to_have)}")
    blank = sum(not t.careers_url for t in c.watch_list)
    print(f"  Watch list:   {len(c.watch_list)} companies, {blank} without a careers URL")
    if unknown := score.unknown_rules(p):
        print(f"  WARNING: the tool has no check for these rules, so they do nothing: "
              f"{', '.join(unknown)}")
    if todos := open_todos(c):
        print(f"  Still marked TODO ({len(todos)}):")
        for t in todos:
            print(f"    {t}")


def check(settings: Settings, candidates: list[Candidate]) -> None:
    for c in candidates:
        _print_candidate(c)
    pending = []
    if in_onedrive(ROOT):
        pending.append("project is inside OneDrive: move it before adding logins")
    if not settings.service_account_path.is_file():
        pending.append(f"{settings.service_account_path} is missing (needed for the sheet)")
    pending += [f"{c.id}: sheet_url is blank in 1_preferences.yaml"
                for c in candidates if not c.prefs.sheet_id]
    print(f"\nRuntime files go to: {settings.runtime_dir}")
    if pending:
        print("Needed before later phases:")
        for item in pending:
            print(f"  - {item}")
    print("\nConfig is valid.")


def setup_sheet(settings: Settings, candidate: Candidate) -> None:
    book = sheet.open_sheet(candidate, settings)
    added = sheet.set_up(book, settings)
    print(f"{candidate.id}: '{book.title}' - " +
          (f"added tabs: {', '.join(added)}" if added else "already set up, nothing changed"))


def collect(settings: Settings, candidates: list[Candidate], read_all: bool = False,
            use_naukri: bool = True, days: int | None = None) -> None:
    """Read each due company once, then give every candidate the jobs that fit them.

    days: a catch-up run looking further back (Naukri's posted-within filter and alert emails);
    over 7 days it also reads 3 pages a search and up to 60 full ads a person.
    """
    global _settings_days
    if days:
        settings.naukri.job_age_days = days
        if days > 7:
            settings.naukri.pages_per_search = max(settings.naukri.pages_per_search, 3)
            settings.naukri.max_ads_per_run = 60
        print(f"Catch-up run: jobs posted in the last {days} days "
              f"({settings.naukri.pages_per_search} Naukri pages a search, up to "
              f"{settings.naukri.max_ads_per_run} full ads a person).", flush=True)
    _settings_days = settings.naukri.job_age_days
    companies = {}
    for c in candidates:
        for t in c.watch_list:
            companies.setdefault(t.company.casefold(), t)
    query = ats.Query(
        max_pages=settings.rate_limits.max_pages_per_source,
        cities=sorted({n.city.title() for c in candidates for n in c.prefs.location.near_home}),
        wanted_title=lambda title: any(rules.match_role(title, c.prefs) for c in candidates))
    web = Web(settings.rate_limits.page_delay_seconds)
    found: dict[str, list[ats.Job]] = {}
    manual = []
    sources.start()
    today = date.today()
    book = checks.Checks(settings.company_checks)
    read, useful_n, trouble = 0, 0, []
    due = {k: t for k, t in companies.items() if read_all or book.due(k, today)}
    resting = sorted((book.get(k) for k in companies if k not in due), key=lambda s: s.next_read)
    print(f"Reading {len(due)} of {len(companies)} company portals"
          + (f" ({len(resting)} resting, see the end)" if resting else "") + "...")
    for key, company in due.items():
        try:
            result = ats.collect(web, company, query)
        except (Blocked, ats.Unsupported) as e:
            outcome = "blocked" if isinstance(e, Blocked) else "unsupported"
            s = book.record(key, company.company, outcome, today, str(e))
            manual.append(f"{company.company}: {e} (next try {s.next_read:%d %b})")
            if outcome == "blocked":
                trouble.append(f"{company.company} blocked")
            continue
        except (httpx.HTTPError, KeyError, IndexError, TypeError, ValueError) as e:
            why = f"could not read the feed ({type(e).__name__}: {str(e).splitlines()[0][:120]})"
            book.record(key, company.company, "error", today, why)
            manual.append(f"{company.company}: {why}")
            trouble.append(f"{company.company} error")
            continue
        found[key] = ats.dedupe(result.jobs)
        read += 1
        watchers = [c for c in candidates
                    if any(t.company.casefold() == key for t in c.watch_list)]
        useful = sum(1 for j in found[key]
                     if any(not score.quick_check(j, c.prefs).dropped for c in watchers))
        useful_n += bool(useful)
        s = book.record(key, company.company, "useful" if useful else "quiet", today,
                        f"{len(found[key])} jobs, {useful} useful")
        note = " (page limit reached, some not read)" if result.truncated else ""
        later = "" if useful else f", nothing useful - next read {s.next_read:%d %b}"
        print(f"  {company.company}: {len(found[key])} jobs, {useful} useful{note}{later}",
              flush=True)
    book.close()
    if due or resting:
        sources.note("company sites", sources.PARTIAL if trouble else sources.OK,
                     f"{read} read ({useful_n} with useful jobs), {len(resting)} resting by plan"
                     + (f"; not read: {', '.join(trouble)}" if trouble else ""))
    theirs = {c.id: [j for t in c.watch_list for j in found.get(t.company.casefold(), [])]
              for c in candidates}
    board_jobs: list[ats.Job] = []
    for board in _remote_boards(settings, web, candidates, manual):
        board_jobs += board
        for c in candidates:
            theirs[c.id] += board
    if settings.sources.get("naukri") and use_naukri:
        for c in candidates:
            theirs[c.id] += _naukri(settings, c, manual)
    if settings.sources.get("jobfeed", True):
        for c in candidates:
            theirs[c.id] += _jobfeed(settings, c, manual)
    if settings.sources.get("email_alerts"):
        for c in candidates:
            theirs[c.id] += _email_alerts(c, manual)
    theirs = {cid: _one_per_job(jobs) for cid, jobs in theirs.items()}
    _fill_countries(candidates, [j for jobs in theirs.values() for j in jobs])
    worth_opening = {id(j): j for c in candidates for j in theirs[c.id]
                     if not score.quick_check(j, c.prefs).dropped}
    _add_ad_texts(settings, web, list(worth_opening.values()))
    _company_postings(settings, web, list(worth_opening.values()))
    _copies(settings, web, candidates, list(worth_opening.values()))
    careers = company_site.known_careers(ROOT)
    for c in candidates:
        try:
            n = employers.update(settings, web, c, board_jobs, careers)
            print(f"  employers to watch for {c.id}: {len(employers.load(settings, c.id))} ({n} new)", flush=True)
        except Exception as e:  # suggestions only: never stops the run
            manual.append(f"Employers to watch for {c.id}: not updated ({type(e).__name__}: {str(e)[:100]})")
    # Word rarity for the CV match, learned from every ad read this run.
    cvmatch.set_corpus({j.url: j.description for jobs in [*found.values(), *theirs.values()]
                        for j in jobs}.values())
    for c in candidates:
        sources.save(settings, c.id)
        _deliver(settings, c, theirs[c.id])
    if manual:
        print(f"\nNot read, check by hand ({len(manual)}):")
        for m in manual:
            print(f"  - {m}")
    if resting:
        print(f"\nResting, not read today ({len(resting)}; 'collect --all' reads them anyway):")
        for s in resting:
            print(f"  - {s.company}: next read {s.next_read:%d %b} (last: {s.outcome}, {s.detail})")


_settings_days = 7    # set by collect() from settings.naukri.job_age_days


def _email_alerts(c: Candidate, manual: list[str]) -> list[ats.Job]:
    """Jobs from the candidate's job-alert emails of the last N days (Naukri's job_age_days; read-only)."""
    if not c.logins.JOB_ALERTS_EMAIL:
        return []
    from .collectors import email_alerts
    try:
        alerts = email_alerts.read_alerts(c, days=_settings_days)
    except Exception as e:   # InboxError, or Gmail dropping the connection (25 Dec 2026): never stop the run
        e = e if isinstance(e, email_alerts.InboxError) else f"Gmail connection failed ({type(e).__name__}); try again next run"
        manual.append(f"Job-alert emails for {c.id}: {e}")
        sources.note("alert emails", sources.FAILED, str(e)[:160], c.id)
        return []
    jobs, waiting = email_alerts.jobs_from_alerts(alerts)
    print(f"  alert emails for {c.id}: {len(alerts)} read, {len(jobs)} jobs", flush=True)
    for site, n in waiting.items():
        manual.append(f"{c.id}: {n} alert email(s) from {site} not read yet (no reader for its layout)")
    sources.note("alert emails", sources.PARTIAL if waiting else sources.OK,
                 f"{len(alerts)} read, {len(jobs)} jobs" + (
                     "; no reader yet for: " + ", ".join(f"{k} ({n})" for k, n in waiting.items())
                     if waiting else ""), c.id)
    return jobs


def _one_per_job(jobs: list[ats.Job]) -> list[ats.Job]:
    """Drop repeats of the same job seen on several sources: same link, or same employer + title.

    The first one wins, and sources are added in order: company site, remote boards, Naukri.
    """
    seen, out = set(), []
    for j in jobs:
        keys = {j.url, (j.company.casefold().strip(), frozenset(rules.words(j.title)))}
        if keys & seen:
            continue
        seen |= keys
        out.append(j)
    return out


def _remote_boards(settings: Settings, web: Web, candidates: list[Candidate],
                   manual: list[str]) -> list[list[ats.Job]]:
    """Jobs from the remote-only boards switched on in settings, shared by all candidates."""
    titles = [t for c in candidates for role in c.prefs.roles.values() for t in role.titles]
    cities = sorted({n.city.title() for c in candidates for n in c.prefs.location.near_home})
    companies = [t.company for c in candidates for t in c.watch_list]
    readers = {"himalayas": lambda: remote_boards.himalayas(web, titles),
               "weworkremotely": lambda: remote_boards.weworkremotely(web),
               "remoteok": lambda: remote_boards.remoteok(web),
               "jobicy": lambda: remote_boards.jobicy(web),
               "workingnomads": lambda: remote_boards.workingnomads(web),
               # freehire allows 300 searches a minute: a short gap is still polite (22 Dec 2026)
               "freehire": lambda: freehire.search(Web((1, 3)), titles, cities, days=max(_settings_days, 14),
                                                   pages=5 if _settings_days > 14 else 2, companies=companies)}
    out = []
    for name, read in readers.items():
        if not settings.sources.get(name):
            continue
        try:
            jobs, skipped = read()
        except (Blocked, httpx.HTTPError, ValueError, KeyError, TypeError, ET.ParseError) as e:
            manual.append(f"{name}: could not read ({type(e).__name__}: {str(e).splitlines()[0][:100]})")
            sources.note(name, sources.FAILED, f"could not read ({type(e).__name__})")
            continue
        kind = "jobs (home cities or remote from India)" if name == "freehire" else "remote jobs"
        sources.note(name, sources.OK if jobs else sources.PARTIAL, f"{len(jobs)} {kind}")
        print(f"  {name}: {len(jobs)} {kind} ({skipped} skipped: other countries only)", flush=True)
        out.append(jobs)
    return out


def _ad_cache(settings: Settings) -> sqlite3.Connection:
    settings.ad_cache.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(settings.ad_cache)
    db.execute("CREATE TABLE IF NOT EXISTS ad (url TEXT PRIMARY KEY, text TEXT, read_on TEXT)")
    return db


def _jobfeed(settings: Settings, c: Candidate, manual: list[str]) -> list[ats.Job]:
    """The jobs iimjobs and Hirist recommend to this person (24 Dec 2026), read in their own profile.
    Only for sites the bot applies on (apply.auto_apply_on); they go through the rules like any job."""
    sites = [s for s in ("iimjobs", "hirist") if s in getattr(c.prefs.apply, "auto_apply_on", [])]
    profile = settings.browser_profile(c.id)
    if not sites or not profile.is_dir():
        return []
    from .collectors import jobfeed
    print(f"  Recommended jobs for {c.id} on {', '.join(sites)} (Edge window opens; please leave it alone)...",
          flush=True)
    try:
        out = jobfeed.collect(profile, sites, pages=2)
    except Exception as e:  # browser failed to start, profile in use...
        manual.append(f"Recommended jobs for {c.id}: could not run ({type(e).__name__}: {str(e).splitlines()[0][:120]})")
        sources.note("recommended", sources.FAILED, "could not start Edge (is a window of this person's "
                     "profile still open?)", c.id)
        return []
    for site, why in out.stopped.items():
        manual.append(f"Recommended jobs on {site} for {c.id}: stopped - {why}. Nothing was bypassed; "
                      f"sign in again with: python -m jobhunter login {c.id} {site}")
        if "sign-in" in why:
            signin.record(settings, c.id, site, signin.SIGNED_OUT, "found by the morning search")
    for site in sites:
        if site in out.pages and site not in out.stopped:
            signin.record(settings, c.id, site, signin.OK)
    line = "; ".join(f"{s}: {sum(j.source == s for j in out.jobs)} jobs" + (f" (stopped: {out.stopped[s]})"
                     if s in out.stopped else "") for s in sites)
    print(f"  Recommended jobs for {c.id}: {line}", flush=True)
    sources.note("recommended", sources.FAILED if not out.jobs else sources.PARTIAL if out.stopped else sources.OK,
                 line, c.id)
    return out.jobs


def _naukri(settings: Settings, c: Candidate, manual: list[str]) -> list[ats.Job]:
    """Naukri jobs for one candidate, searched in their own logged-in Edge profile."""
    profile = settings.browser_profile(c.id)
    if not profile.is_dir():
        manual.append(f"Naukri for {c.id}: not signed in yet. Run: python -m jobhunter login {c.id}")
        signin.record(settings, c.id, "naukri", signin.NEVER)
        sources.note("naukri", sources.FAILED, "not signed in yet: sign in once on the laptop", c.id)
        return []
    try:
        from .collectors import naukri
    except ImportError:
        manual.append("Naukri: Playwright is not installed (pip install playwright)")
        return []
    places = [n.city for n in c.prefs.location.near_home] + ([None] if c.prefs.location.remote else [])
    titles = list(dict.fromkeys(t for role in c.prefs.roles.values() for t in role.titles))
    searches = [naukri.Search(t, city) for t in titles for city in places]
    db = _ad_cache(settings)
    known = dict(db.execute("SELECT url, text FROM ad"))
    cfg = settings.naukri
    print(f"  Naukri for {c.id}: {len(searches)} searches (Edge window opens; please leave it alone)...",
          flush=True)
    try:
        out = naukri.collect(settings.browser_profile(c.id), searches,
                             int(c.prefs.candidate.total_experience_years),
                             pages=cfg.pages_per_search, job_age_days=cfg.job_age_days,
                             delay=settings.rate_limits.page_delay_seconds,
                             wanted=lambda j: not score.quick_check(j, c.prefs).dropped,
                             known_ads=set(known), max_ads=cfg.max_ads_per_run,
                             sample_file=settings.runtime_dir / "logs" / f"naukri_sample_{c.id}.json")
    except Exception as e:  # browser failed to start, profile in use...
        db.close()
        manual.append(f"Naukri for {c.id}: could not run ({type(e).__name__}: {str(e).splitlines()[0][:120]})")
        sources.note("naukri", sources.FAILED, "could not start Edge (is a window of this person's profile "
                     "still open?)", c.id)
        return []
    with db:
        db.executemany("INSERT OR REPLACE INTO ad VALUES (?, ?, ?)",
                       [(u, t, date.today().isoformat()) for u, t in out.ad_texts.items()])
    db.close()
    known.update(out.ad_texts)
    for j in out.jobs:
        j.description = known.get(j.url) or j.description  # full ad if read, else the list summary
    print(f"  Naukri for {c.id}: {len(out.jobs)} jobs from {out.pages} pages, "
          f"{len(out.ad_texts)} full ads read", flush=True)
    if out.signed_in is not None:
        signin.record(settings, c.id, "naukri", signin.OK if out.signed_in else signin.SIGNED_OUT,
                      "" if out.signed_in else "found by the morning search")
    if not out.signed_in and out.signed_in is not None:
        manual.append(f"Naukri for {c.id}: signed out (searching still works, applying does not). "
                      f"Sign in again: the button on the jobs page, or python -m jobhunter login {c.id}")
    line = f"{len(out.jobs)} jobs from {out.pages} pages, {len(out.ad_texts)} full ads"
    if out.recommended:
        line += f", {out.recommended} from Recommended jobs"
    if out.signed_in is False:
        line += "; signed out (searching works, applying does not)"
    if out.stopped:
        line += f"; stopped: {out.stopped}"
    sources.note("naukri", sources.FAILED if not out.jobs else
                 sources.PARTIAL if out.stopped or out.signed_in is False else sources.OK, line, c.id)
    if out.stopped:
        manual.append(f"Naukri for {c.id}: stopped early - {out.stopped}. Nothing was bypassed; "
                      f"if it asks you to sign in, run: python -m jobhunter login {c.id}")
    return out.jobs


def _add_ad_texts(settings: Settings, web: Web, jobs: list[ats.Job]) -> None:
    """Fill missing ad texts, opening each ad only once ever."""
    path = settings.ad_cache
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path)
    db.execute("CREATE TABLE IF NOT EXISTS ad (url TEXT PRIMARY KEY, text TEXT, read_on TEXT)")
    known = dict(db.execute("SELECT url, text FROM ad"))
    todo = [j for j in jobs if not j.description and j.url not in known]
    if todo:
        print(f"Opening {len(todo)} new ads for their full text...", flush=True)
    for j in todo:
        try:
            text = ats.ad_text(web, j)
        except (Blocked, httpx.HTTPError, KeyError, IndexError, TypeError, ValueError):
            continue  # the job stays, marked AD TEXT NOT READ, and is tried again next run
        if text:
            known[j.url] = text
            with db:
                db.execute("INSERT OR REPLACE INTO ad VALUES (?, ?, ?)",
                           (j.url, text, date.today().isoformat()))
    db.close()
    for j in jobs:
        j.description = j.description or known.get(j.url, "")


def _company_postings(settings: Settings, web: Web, jobs: list[ats.Job]) -> None:
    """Board jobs (We Work Remotely, Himalayas): find the same job on the employer's own site."""
    board = [j for j in jobs if j.source in company_site.BOARDS]
    if not board:
        return
    db = _ad_cache(settings)
    try:
        n = company_site.fill(web, db, board, careers=company_site.known_careers(ROOT))
    finally:
        db.close()
    print(f"  company sites for board jobs: {n} of {len(board)} found on the employer's own site", flush=True)
    sources.note("employer links", sources.OK, f"{n} of {len(board)} board jobs linked to the employer's own site")


def _saved_pool(settings: Settings, candidates: list[Candidate], cache: dict) -> list[tuple]:
    """(company, title, link, ad text) for every saved job from a source whose ad can be read."""
    pool = []
    for c in candidates:
        folder = settings.output(c.id)
        for p in folder.glob("*.csv"):
            if not report.FILE.match(p.name):
                continue
            with p.open(encoding="utf-8-sig", newline="") as f:
                pool += [(r["company"], r["title"], r["url"], cache.get(r["url"], ""))
                         for r in csv.DictReader(f) if r.get("url") and r.get("source") not in copies.NO_AD]
    return pool


def _copies(settings: Settings, web: Web | None, candidates: list[Candidate], jobs: list[ats.Job]) -> None:
    """Glassdoor/Indeed/LinkedIn jobs (no readable ad): the same job from another source, DATA/second_links.csv
    or freehire."""
    blocked = [j for j in jobs if j.source in copies.NO_AD]
    if not blocked:
        return
    db = _ad_cache(settings)
    try:
        if web is not None:
            copies.resolve(web, db, ROOT, errors=(Blocked, httpx.HTTPError, ats.Unsupported, KeyError,
                                                   IndexError, TypeError, ValueError))
        cache = dict(db.execute("SELECT url, text FROM ad"))
        pool = _saved_pool(settings, candidates, cache) + [
            (j.company, j.title, j.url, j.description) for j in jobs if j.source not in copies.NO_AD]
        copies.attach(blocked, pool, ROOT)                  # twins first: no search needed for those
        if web is not None:
            copies.look_up(web, db, ROOT, blocked, errors=(Blocked, httpx.HTTPError, KeyError, ValueError))
            cache = dict(db.execute("SELECT url, text FROM ad"))
    finally:
        db.close()
    for j in blocked:
        if len(j.description or "") < 600 and len(cache.get(j.url, "")) >= 600:
            j.description = cache[j.url]
    n = copies.attach(blocked, pool, ROOT)
    print(f"  Glassdoor/Indeed/LinkedIn jobs: {n} of {len(blocked)} found somewhere readable", flush=True)
    sources.note("second links", sources.OK, f"{n} of {len(blocked)} Glassdoor/Indeed/LinkedIn jobs found on another site")


def _keep_ad_texts(settings: Settings, jobs: list[ats.Job]) -> None:
    """Save every full ad read this run (18 Dec 2026), so a later re-check scores the whole ad."""
    db = _ad_cache(settings)
    with db:
        db.executemany("INSERT OR IGNORE INTO ad VALUES (?, ?, ?)",
                       [(j.url, j.description, date.today().isoformat()) for j in jobs
                        if len(j.description or "") >= 600])
    db.close()


def _auto_pick(settings: Settings, c: Candidate, keep: list[dict], taken: list[dict] = ()) -> None:
    """Tag the day's best jobs that meet every auto-pick rule (best score first, per_day a site at most,
    counting the rows already tagged today: taken).

    trial: the page shows "would auto-apply", nothing is sent. on: the apply run after the 8 am search
    (and the 7 pm one) applies to them.
    Jobs already applied to or handled before are not picked again.
    """
    rule = c.prefs.apply.auto_pick
    if rule.mode == "off":
        return
    from .apply_jobs import log_path, read_log
    log = read_log(log_path(settings, c.id))
    seen = {r["url"] for r in log}
    # 22 Dec 2026: the same job on another site (same firm, same title words) is not picked twice.
    done = [(copies.firm(r["company"]), r["title"]) for r in log] + [(copies.firm(r["company"]), r["title"]) for r in taken]
    fresh = []
    for r in keep:
        if not r["_pick_ok"] or r["url"] in seen:
            continue
        if any(f == copies.firm(r["company"]) and _maybe_same(t, r["title"]) for f, t in done):
            continue
        done.append((copies.firm(r["company"]), r["title"]))
        fresh.append(r)
    old = {id(r) for r in taken}
    picks = [r for r in _per_site(list(taken) + fresh, rule.per_day) if id(r) not in old]
    for r in picks:
        r["auto_pick"] = rule.mode
    if picks:
        print(f"  auto-pick ({rule.mode}): " + "; ".join(f"{r['score']} {r['title']} | {r['company']}" for r in picks))


FIT_FILE = "freehire_fit.csv"     # in the candidate's output folder: our job link -> freehire fit band


def fit_check(settings: Settings, c: Candidate) -> None:
    """freehire's skills fit next to our score (22 Dec 2026). Writes output/freehire_fit.csv (read by
    the page: 'freehire fit 75%+') and output/fit_compare_<date>.csv, biggest disagreements first."""
    key = c.logins.FREEHIRE_API_KEY.get_secret_value().strip()
    if not key:
        print(f"{c.id}: no FREEHIRE_API_KEY in 3_logins.env")
        return
    cities = sorted({n.city.title() for n in c.prefs.location.near_home})
    fit = freehire.fit_bands(Web((1, 3)), key, cities)
    by_firm: dict[str, list] = {}
    for slug, f in fit.items():
        by_firm.setdefault(copies.firm(f["company"]), []).append((slug, f))
    rows = report.load_rows(settings.output(c.id))
    matched = []
    for r in rows:
        slug = next((u.rsplit("/", 1)[-1] for u in (r["url"], r.get("also_url", "")) if "freehire.me/jobs/" in (u or "")), "")
        f = fit.get(slug)
        if not f:
            same = [x for x in by_firm.get(copies.firm(r["company"]), []) if copies.twin(x[1]["title"], r["title"])]
            if same:
                slug, f = same[0]
        if f:
            matched.append((r, slug, f["band"]))
    folder = settings.output(c.id)
    with (folder / FIT_FILE).open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["url", "fit_band", "freehire_url", "checked_on"])
        w.writerows([(r["url"], b, f"https://freehire.me/jobs/{s}", date.today().isoformat()) for r, s, b in matched])
    ours = {id(r) for r, _, _ in matched}
    compare = [{"freehire_fit": f"{b}%+", "our_score": r["score"],
                "ours": r["reason"].split(";")[0].removeprefix("DROPPED: ") if r.get("dropped") else "listed",
                "title": r["title"], "company": r["company"], "source": r["source"], "url": r["url"]}
               for r, _, b in matched]
    compare.sort(key=lambda x: -abs((int(x["freehire_fit"][:2]) + 10) - int(x["our_score"] or 0)))
    path = folder / f"fit_compare_{date.today().isoformat()}.csv"
    with path.open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, list(compare[0]) if compare else ["freehire_fit"])
        w.writeheader()
        w.writerows(compare)
    listed = [r for r in rows if not r.get("dropped")]
    top = [r for r in listed if int(r["score"] or 0) >= 70]
    print(f"{c.id}: freehire fit read for {len(fit)} jobs (75%+: {sum(f['band'] == 75 for f in fit.values())}); "
          f"{len(matched)} of our saved jobs found there.")
    print(f"  our 70+ jobs: {len(top)}, of them freehire 50%+: {sum(id(r) in ours for r in top)}")
    print(f"  freehire 50%+ jobs we dropped: {sum(1 for r, _, _ in matched if r.get('dropped'))}")
    print(f"  {path}")


def _sync_sheets(settings: Settings, chosen: list[Candidate]) -> None:
    """The 'Applied jobs' Google Sheet: links pasted there count as applied; the tab is rewritten.
    A failure is reported and never stops the run."""
    from . import applied_sheet
    for c in chosen:
        try:
            line = applied_sheet.sync(settings, c)
            if line:
                print(f"{c.id}: {line}")
                report.write(settings, c)     # the page's Applied tab follows the sheet
        except Exception as e:
            print(f"{c.id}: applied-jobs sheet not updated ({type(e).__name__}: {str(e).splitlines()[0][:150] if str(e) else ''})")


def record_applied(settings: Settings, c: Candidate, urls: list[str], on: dict[str, str] | None = None) -> int:
    """Jobs the person applied to by hand, into applied.csv (22 Dec 2026): the page shows
    'Applied by you', the bot never opens them, and the Progress panel counts them as yours."""
    from .apply_jobs import APPLIED, log_path, read_log, site_of, write_log
    saved = {r["url"]: r for r in report.load_rows(settings.output(c.id))}
    path = log_path(settings, c.id)
    log = read_log(path)
    have = {r["url"] for r in log if r["status"] == APPLIED}
    new = [{"url": u, "site": site_of(u) or "", "title": saved.get(u, {}).get("title", ""),
            "company": saved.get(u, {}).get("company", ""), "status": APPLIED,
            "on": (on or {}).get(u) or date.today().isoformat(), "detail": "applied by you"}
           for u in dict.fromkeys(u.strip() for u in urls) if u and u not in have]
    write_log(path, log + new)
    return len(new)


def _maybe_same(a: str, b: str) -> bool:
    return copies.same_job(a, b)


def _per_site(rows: list[dict], per_day: int) -> list[dict]:
    """The first per_day rows of each site (rows are best score first)."""
    count: dict[str, int] = {}
    out = []
    for r in rows:
        if count.get(r["source"], 0) < per_day:
            count[r["source"]] = count.get(r["source"], 0) + 1
            out.append(r)
    return out


def _merge_with_today(folder, keep: list[dict], drop: list[dict]) -> tuple[list[dict], list[dict]]:
    """Add an earlier run's results from today. This run's verdict on a job wins."""
    fresh = {r["url"] for r in keep + drop}
    for name, bucket in (("jobs", keep), ("dropped", drop)):
        path = folder / f"{name}_{date.today().isoformat()}.csv"
        if path.is_file():
            with path.open(encoding="utf-8-sig", newline="") as f:
                bucket += [r for r in csv.DictReader(f) if r.get("url") and r["url"] not in fresh]
    num = lambda r: int(float(r.get("score") or 0))
    keep.sort(key=lambda r: -num(r))
    drop.sort(key=lambda r: (-num(r), r.get("reason", ""), r.get("company", "")))
    return keep, drop


def _excerpt(text: str, limit: int = 700) -> str:
    """The start of the ad as plain text, for the jobs page."""
    text = re.sub(r"<[^>]+>", " ", text or "")
    text = re.sub(r"&nbsp;|&amp;|&#39;|&quot;", lambda m: {"&nbsp;": " ", "&amp;": "&", "&#39;": "'",
                                                          "&quot;": '"'}[m[0]], text)
    text = re.sub(r"\s+", " ", text).strip()
    return text if len(text) <= limit else text[:limit].rsplit(" ", 1)[0] + " …"


def _pay(settings: Settings, j: ats.Job, v) -> str:
    """The pay the ad states, shown in INR LPA ("" when not stated)."""
    remote_india = "remote" in (v.location_bucket or "").lower()
    p = extract.pay(f"{j.title}\n{j.description}", settings.fx_rates_to_inr, remote_india)
    return p.shown() if p else ""


def _pay_lpa(settings: Settings, j: ats.Job, v) -> str:
    """Top of the stated pay in INR lakhs a year, as a number for the page's filters."""
    p = extract.pay(f"{j.title}\n{j.description}", settings.fx_rates_to_inr, "remote" in (v.location_bucket or ""))
    return f"{p.high_lpa:g}" if p else ""


LEGAL = {"ltd", "limited", "pvt", "private", "llc", "inc", "pjsc", "psc", "plc", "co", "company",
         "group", "india", "corp", "corporation", "the"}


def firm_key(name: str) -> str:
    """Employer name without legal words: "Mashreq Bank PSC" ~ "Mashreq Bank". Exact match only."""
    return " ".join(w for w in re.findall(r"[a-z0-9&]+", name.casefold().replace(".", "")) if w not in LEGAL)


def _fill_countries(candidates: list[Candidate], jobs: list[ats.Job]) -> None:
    """Board and email jobs (Naukri, Hirist, remote boards) carry no employer country, so the Gulf
    tier could never apply to them. Take it from the watch lists when the employer is on one."""
    known = {firm_key(t.company): t.country for c in candidates for t in c.watch_list if t.country}
    for j in jobs:
        if not j.company_country:
            j.company_country = known.get(firm_key(j.company), "")


CSV_EXTRA = ["apply_how", "rating", "rating_count", "rating_url", "auto_pick", "cv_match", "cv_has",
             "cv_missing", "experience", "pay", "pay_lpa", "perks", "skills", "matches", "gaps", "level", "distance",
             "highlight", "apply_url", "also_url", "also_where", "ad_excerpt"]


def recheck_saved(settings: Settings, c: Candidate) -> tuple[int, int]:
    """Score every saved job again with today's rules (no new search): listed and dropped, all
    days. The full ad from the cache when there is one, else the saved start of the ad (then scored
    as an ad only partly read). Pay and experience are read again too. Returns (re-scored, newly dropped)."""
    import sqlite3
    folder = settings.output(c.id)
    score.FX = settings.fx_rates_to_inr
    cache = {}
    if settings.ad_cache.is_file():
        cache = dict(sqlite3.connect(settings.ad_cache).execute("select url, text from ad").fetchall())
    days = sorted({m.group(2) for p in folder.glob("*.csv") if (m := report.FILE.match(p.name))})
    version = settings.scoring_version
    texts = [t for t in cache.values() if t]
    cvmatch.set_corpus(texts)
    cvs = cvmatch.candidate_cvs(c.folder, c.prefs) if version >= 2 else None
    rescored = newly = 0
    pool = _saved_pool(settings, [c], cache)
    for day in days:
        jf, df = folder / f"jobs_{day}.csv", folder / f"dropped_{day}.csv"
        rows = []
        for path, was_dropped in ((jf, False), (df, True)):
            if path.is_file():
                with path.open(encoding="utf-8-sig", newline="") as f:
                    rows += [(r, was_dropped) for r in csv.DictReader(f) if r.get("url")]
        keep, drop = [], []
        for r, was_dropped in rows:
            r = {k: report._clean(v or "") for k, v in r.items() if k}
            j = ats.Job(source=r["source"], external_id=r["url"], title=r["title"], company=r["company"],
                        company_country=r.get("company_country", ""), location=r["location"],
                        remote=r.get("location_bucket") == "remote", url=r["url"],
                        description=cache.get(r["url"]) or r.get("ad_excerpt", "").removesuffix(" …"),
                        posted_at=None, apply_url=r.get("apply_url", ""))
            j.apply_how, j.rating, j.rating_url = r.get("apply_how", ""), r.get("rating", ""), r.get("rating_url", "")
            j.also_url, j.also_where = r.get("also_url", ""), r.get("also_where", "")
            if j.source in copies.NO_AD:
                copies.attach([j], pool, ROOT)
            if m := re.match(r"(\d+)(?:-(\d+))?", r.get("experience", "")):
                j.experience = f"{m[1]}{'-' + m[2] if m[2] else '+'} years experience"
            v = score.full_check(j, c.prefs, cvs, version)
            rescored += 1
            if v.dropped == "location":
                continue
            if not v.dropped and v.score < c.prefs.apply.min_score_to_list and len(j.description) >= 600:
                v.dropped = f"score below {c.prefs.apply.min_score_to_list}"
            row = _row(settings, c, j, v, r.get("date_found") or day)
            row.update({k: r[k] for k in ("status", "applied_on", "notes", "rating_count") if r.get(k)})
            row["reason"] = "; ".join([p for p in row["reason"].split("; ") if p.strip()] + [f"re-checked {date.today().isoformat()}"])
            if r.get("auto_pick") and row["_pick_ok"]:
                row["auto_pick"] = r["auto_pick"]
            if v.dropped:
                newly += not was_dropped
                drop.append({**row, "reason": f"DROPPED: {v.dropped}; {row['reason']}", "status": "Dropped"})
            else:
                keep.append(row)
        keep.sort(key=lambda r: -int(r["score"]))
        drop.sort(key=lambda r: (-int(r["score"]), r["reason"], r["company"]))
        if day == date.today().isoformat():
            # 22 Dec 2026: today's rules may pick more (the apply run reads today's file only).
            _auto_pick(settings, c, [r for r in keep if not r.get("auto_pick")],
                       taken=[r for r in keep if r.get("auto_pick")])
        for path, content in ((jf, keep), (df, drop)):
            _write_rows(settings, path, content)
    return rescored, newly


def _row(settings: Settings, c: Candidate, j: ats.Job, v, found_on: str) -> dict:
    """One job as a CSV row."""
    from . import distance
    tier_place = {t.tier for t in c.prefs.companies.preference_tiers if t.countries}
    km = distance.for_job(j, c, v.location_bucket)
    road = float(m[1]) if (m := re.match(r"~?(\d+(?:\.\d+)?) km", km)) else None
    return {"date_found": found_on, "score": v.score, "title": j.title,
            "company": j.company, "company_country": j.company_country,
            "employer_tier": v.employer_tier, "matched_good_to_have": ", ".join(v.matched),
            "location": j.location, "location_bucket": v.location_bucket, "source": j.source,
            "url": j.url, "apply_how": j.apply_how, "rating": j.rating, "rating_count": j.rating_count or "",
            "rating_url": j.rating_url, "auto_pick": "",
            "_pick_ok": not score.auto_pick_ok(j, v, c.prefs, road), "cv_variant": v.cv_variant, "cv_match": v.cv_match,
            "cv_has": v.cv_has, "cv_missing": v.cv_missing, "reason": v.reason, "status": "New",
            "experience": score.experience_text(j), "pay": _pay(settings, j, v),
            "pay_lpa": _pay_lpa(settings, j, v),
            "perks": ", ".join(extract.perks(j.description)),
            "skills": v.skills, "matches": v.matches, "gaps": v.gaps, "level": v.level,
            "distance": km,
            # 18 Dec 2026: a Gulf-HQ employer's remote job is shown green on the page.
            "highlight": "gulf remote" if v.employer_tier in tier_place and v.location_bucket == "remote" else "",
            "apply_url": j.apply_url or company_site.from_ad(j.description)[0],
            "also_url": j.also_url, "also_where": j.also_where,
            "ad_excerpt": _excerpt(j.description)}


def _strict(j: ats.Job, c: Candidate) -> str:
    """The strict experience and pay rules alone, for rows that keep their score."""
    prefs, text = c.prefs, f"{j.title}\n{j.description}"
    years = score.years_asked(j.description) or score.years_asked(j.experience)
    s = prefs.seniority
    if years:
        floor = s.min_years_required if years[1] else (s.min_years_open_ended or s.min_years_required)
        if (years[1] or years[0]) < floor or years[0] > s.max_years_required or \
                (s.min_years_lower_end and years[0] < s.min_years_lower_end):
            return f"asks {years[0]}{'-' + str(years[1]) if years[1] else '+'} years"
    wanted = prefs.compensation.min_ctc_inr_lpa
    if wanted and (pay := score.stated_pay_lpa(text)) is not None and pay < wanted:
        return f"pay {pay:g} LPA, below the minimum {wanted:g}"
    return ""


def _write_rows(settings: Settings, path: Path, rows: list[dict]) -> None:
    with path.open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, settings.google.sheet_columns + CSV_EXTRA, extrasaction="ignore")
        writer.writeheader()
        # Excel runs cells starting with = + - @ as formulas; a leading ' stops that.
        writer.writerows({k: f"'{v}" if str(v)[:1] in tuple("=+-@") and not str(v).startswith("'") else v
                          for k, v in r.items()} for r in rows)


def _deliver(settings: Settings, c: Candidate, jobs: list[ats.Job]) -> None:
    keep, drop = [], []
    score.FX = settings.fx_rates_to_inr      # pay is a strict filter in any currency
    version = settings.scoring_version
    cvs = cvmatch.candidate_cvs(c.folder, c.prefs) if version >= 2 else None
    _keep_ad_texts(settings, jobs)
    for j in jobs:
        v = score.full_check(j, c.prefs, cvs, version)
        if v.dropped == "location":
            continue  # most jobs; not worth listing
        # Without the ad text, skills and experience cannot score, so a low score means little:
        # list the job (marked AD TEXT NOT READ) rather than hide a good title.
        if not v.dropped and v.score < c.prefs.apply.min_score_to_list and j.description:
            v.dropped = f"score below {c.prefs.apply.min_score_to_list}"
        row = _row(settings, c, j, v, date.today().isoformat())
        if v.dropped:
            drop.append({**row, "reason": "; ".join(filter(None, [f"DROPPED: {v.dropped}", v.reason])),
                         "status": "Dropped"})
        else:
            keep.append(row)
    keep.sort(key=lambda r: -r["score"])
    drop.sort(key=lambda r: (-r["score"], r["reason"], r["company"]))
    _auto_pick(settings, c, keep)
    print(f"\n{c.id}: {len(keep)} jobs listed, {len(drop)} in the right place but dropped")
    folder = settings.output(c.id)
    folder.mkdir(parents=True, exist_ok=True)
    keep, drop = _merge_with_today(folder, keep, drop)
    # Several runs in a day: per_day (per site) counts the whole day, best scores first (keep is sorted).
    tagged = [r for r in keep if r.get("auto_pick")]
    still = {id(r) for r in _per_site(tagged, c.prefs.apply.auto_pick.per_day)}
    for r in tagged:
        if id(r) not in still:
            r["auto_pick"] = ""
    for name, content in (("jobs", keep), ("dropped", drop)):
        path = folder / f"{name}_{date.today().isoformat()}.csv"
        _write_rows(settings, path, content)
        print(f"  {path}")
    if c.prefs.sheet_id:
        try:
            added = sheet.append_jobs(sheet.open_sheet(c, settings), keep, settings)
            print(f"  Google Sheet: {added} new rows")
        except (ConfigError, sheet.gspread.exceptions.GSpreadException) as e:
            print(f"  Google Sheet NOT updated ({type(e).__name__}: {e}). "
                  f"Has setup-sheet {c.id} been run?")
    else:
        print("  Google Sheet: skipped, sheet_url is blank")
    print(f"  Page: {report.write(settings, c)}")


LOGIN_PAGES = {"naukri": "https://www.naukri.com/nlogin/login",
               "iimjobs": "https://www.iimjobs.com/login",
               "hirist": "https://www.hirist.com/login"}


def login(settings: Settings, c: Candidate, site: str) -> None:
    """Open the candidate's own Edge profile at the site's login page; the person signs in by hand.

    A plain Edge window, not one driven by Playwright: Google refuses "Sign in with Google" in a
    browser under automation. The session is kept in the profile for later runs (which do use
    Playwright with the same profile). Nothing is typed or stored by the tool.
    """
    import os
    import shutil
    import subprocess
    import time
    from pathlib import Path

    profile = settings.browser_profile(c.id)
    if in_onedrive(profile):
        raise ConfigError(f"{profile}: browser profiles must not be inside OneDrive")
    profile.mkdir(parents=True, exist_ok=True)
    edge = shutil.which("msedge") or next(
        (str(p) for p in (Path(os.environ.get("ProgramFiles(x86)", "")) / "Microsoft/Edge/Application/msedge.exe",
                          Path(os.environ.get("ProgramFiles", "")) / "Microsoft/Edge/Application/msedge.exe")
         if p.is_file()), None)
    if not edge:
        print("Microsoft Edge not found.", file=sys.stderr)
        return
    lock = profile / "lockfile"
    if lock.exists():
        try:
            lock.unlink()       # left over from an earlier window; fails if Edge still has it open
        except OSError:
            print(f"{c.id}'s profile is already open in another Edge window. Close it and try again.")
            return
    print(f"Opening Edge for {c.id} ({profile}).\n"
          f"  1. Sign in to {site.title()} in that window (Google sign-in works here, or email/OTP).\n"
          f"  2. When you see your {site.title()} home page, close the window. The login is saved.")
    proc = subprocess.Popen([edge, f"--user-data-dir={profile}", "--no-first-run",
                             "--no-default-browser-check", "--new-window", LOGIN_PAGES[site]])
    time.sleep(5)
    while proc.poll() is None or lock.exists():   # until the person closes the window
        time.sleep(2)
    print(f"{c.id}: window closed, {site.title()} session saved in the profile.")
    # Taken on trust until the next run checks it; clears the page's "signed out" bar now.
    signin.record(settings, c.id, site, signin.OK, "signed in by hand, checked again at the next run")
    try:
        report.write(settings, c)
    except Exception:  # the page is rebuilt by the next run anyway
        pass


def apply_link(settings: Settings, link: str) -> int:
    """Run the apply for the candidate named in a mastersearch://apply/<candidate> link, or open
    their sign-in window for mastersearch://login/<candidate>/<site>.

    The link comes from the browser, so it is checked strictly: only "apply" or "login", only one of
    the active candidates by exact name, and only a known site. Nothing else can be started this way.
    A login link only opens the person's own Edge window at the login page; they sign in by hand.
    """
    import time
    from urllib.parse import unquote, urlsplit

    from . import apply_jobs
    parts = urlsplit(link.strip())
    name = unquote(parts.path.strip("/"))
    active = {c.id: c for c in load_active_candidates(settings)}
    if parts.scheme == "mastersearch" and parts.netloc == "login":
        who, _, site = name.partition("/")
        if who not in active or site not in LOGIN_PAGES:
            print(f"Not a Master Search sign-in link, nothing done: {link[:120]}")
            return 1
        login(settings, active[who], site)
        return 0
    if parts.scheme != "mastersearch" or parts.netloc != "apply" or name not in active:
        print(f"Not a Master Search apply link, nothing done: {link[:120]}")
        return 1
    c = active[name]
    print(f"Master Search - applying for {c.id} (jobs picked on the page)\n")
    # The page saves the apply list just before opening this link; give the download a moment.
    for _ in range(15):
        newest, _, _ = apply_jobs.apply_list(c.id)
        if newest and time.time() - newest.stat().st_mtime < 120:
            break
        time.sleep(2)
    else:
        print("No apply list saved in the last 2 minutes; using the newest one there is.\n")
    apply_jobs.run(settings, c)
    print(f"\nPage updated: {report.write(settings, c)}")
    return 0


class _Tee:
    """Writes to the screen and to the log file at once, so the run window shows its progress."""

    def __init__(self, screen, log):
        self.screen, self.log = screen, log

    def write(self, text):
        for out in (self.screen, self.log):
            try:
                out.write(text)
                out.flush()
            except (OSError, ValueError, UnicodeError):  # a closed window must not stop the run
                pass
        return len(text)

    def flush(self):
        pass

    def isatty(self):
        return False


def main() -> int:
    parser = argparse.ArgumentParser(prog="jobhunter")
    parser.add_argument("--log", help="also write everything shown to this file (appended)")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("check", help="validate settings and candidate folders")
    p.add_argument("candidate", nargs="?", help="default: all active candidates")
    p = sub.add_parser("setup-sheet", help="add the tabs to a candidate's blank Google Sheet")
    p.add_argument("candidate")
    p = sub.add_parser("login", help="open the candidate's own browser to sign in to a job site once")
    p.add_argument("candidate")
    p.add_argument("site", nargs="?", default="naukri", choices=sorted(LOGIN_PAGES))
    p = sub.add_parser("report", help="rebuild each candidate's jobs.html page from saved results")
    p.add_argument("candidate", nargs="?", help="default: all active candidates")
    p = sub.add_parser("recheck", help="apply today's rules to the jobs already saved (no new search)")
    p.add_argument("candidate", nargs="?", help="default: all active candidates")
    p = sub.add_parser("copies", help="Glassdoor/Indeed jobs: read the copies named in DATA/second_links.csv, "
                                      "then score again")
    p.add_argument("candidate", nargs="?", help="default: all active candidates")
    p = sub.add_parser("distances", help="work out road km from home to each known place (OpenStreetMap, once)")
    p.add_argument("candidate", nargs="?", help="default: all active candidates")
    p = sub.add_parser("publish", help="update the PIN-locked phone site (GitHub Pages) for all active candidates")
    p.add_argument("--to", help="only build the site into this folder; do not upload")
    p = sub.add_parser("collect", help="find open jobs on the watch-list companies' portals")
    p.add_argument("candidate", nargs="?", help="default: all active candidates")
    p.add_argument("--all", action="store_true", dest="read_all",
                   help="read every company, including ones resting after empty or blocked reads")
    p.add_argument("--no-naukri", action="store_true",
                   help="skip Naukri (it must not be run by an AI assistant; its robots.txt blocks them)")
    p.add_argument("--days", type=int, choices=[1, 3, 7, 15, 30],
                   help="catch-up: jobs posted in the last N days (default: naukri.job_age_days in settings)")
    p = sub.add_parser("apply", help="apply to the jobs picked on the jobs page: Naukri, iimjobs, Hirist "
                                     "(not for AI assistants)")
    p.add_argument("candidate", nargs="?", help="default: all active candidates")
    p.add_argument("--site", choices=["naukri", "iimjobs", "hirist"], help="only this site")
    p.add_argument("--dry-run", action="store_true",
                   help="open each picked job and say what would happen, without applying")
    p = sub.add_parser("apply-link", help="started by the jobs page's Apply now button (mastersearch:// link)")
    p.add_argument("link")
    p = sub.add_parser("fitcheck", help="compare our scores with freehire's own skills fit (needs FREEHIRE_API_KEY); "
                                        "no candidate = everyone with a key (daily, in the 8 am run)")
    p.add_argument("candidate", nargs="?")
    p = sub.add_parser("profile", help="Naukri profile once a day: headline touch, CV re-upload, recruiter actions, "
                                       "application status, job invites (apply.profile_refresh)")
    p.add_argument("candidate", nargs="?")
    p = sub.add_parser("easyapply", help="easy-apply to the jobs iimjobs and Hirist match to the person (easy_apply_per_day)")
    p.add_argument("candidate", nargs="?")
    p.add_argument("--dry-run", action="store_true", help="list the jobs it would try; send nothing")
    p = sub.add_parser("sheet", help="update the 'Applied jobs' Google Sheet (and take in links pasted there)")
    p.add_argument("candidate", nargs="?")
    p = sub.add_parser("applied", help="record jobs the person applied to by hand (shown 'Applied by you')")
    p.add_argument("candidate")
    p.add_argument("urls", nargs="+")
    args = parser.parse_args()
    if args.log:
        log = open(args.log, "a", encoding="utf-8", buffering=1)
        sys.stdout, sys.stderr = _Tee(sys.stdout, log), _Tee(sys.stderr, log)
    try:
        settings = load_settings()
        if args.command == "setup-sheet":
            load_active_candidates(settings)  # stops if two candidates share one sheet
            setup_sheet(settings, load_candidate(args.candidate, settings))
        elif args.command == "apply-link":
            return apply_link(settings, args.link)
        elif args.command == "fitcheck":
            ids = [args.candidate] if args.candidate else settings.active_candidates
            for cid in ids:
                c = load_candidate(cid, settings)
                if not c.logins.FREEHIRE_API_KEY.get_secret_value().strip():
                    print(f"{cid}: no FREEHIRE_API_KEY, fit check skipped")
                    continue
                try:
                    fit_check(settings, c)
                except Exception as e:          # a freehire hiccup must not stop the morning run
                    print(f"{cid}: freehire fit check failed ({type(e).__name__}: {e})")
                    continue
                print(f"page: {report.write(settings, c)}")
        elif args.command == "applied":
            c = load_candidate(args.candidate, settings)
            n = record_applied(settings, c, args.urls)
            print(f"{c.id}: {n} jobs recorded as applied by you; page: {report.write(settings, c)}")
            _sync_sheets(settings, [c])
        elif args.command == "easyapply":
            from . import easyapply
            for c in ([load_candidate(args.candidate, settings)] if args.candidate else load_active_candidates(settings)):
                if c.prefs.apply.easy_apply_per_day:
                    easyapply.run(settings, c, per_day=c.prefs.apply.easy_apply_per_day, dry_run=args.dry_run)
                    report.write(settings, c)
        elif args.command == "profile":
            from . import naukri_profile
            for c in ([load_candidate(args.candidate, settings)] if args.candidate else load_active_candidates(settings)):
                mode = c.prefs.apply.profile_refresh
                if mode == "off":
                    continue
                print(f"{c.id}: Naukri profile ({mode}{', nothing changed' if mode == 'check' else ''}) "
                      "- Edge opens; please leave it alone", flush=True)
                done = settings.runtime_dir / "logs" / "naukri_profile" / f"{c.id}_last_run.txt"
                if mode == "on" and done.is_file() and done.read_text(encoding="utf-8").startswith(date.today().isoformat()):
                    print(f"{c.id}: already done today"); continue
                for line in naukri_profile.run(settings, c, mode):
                    print("  " + line)
                t = naukri_profile.tracker(settings, c)
                print(f"  tracker: {t['edits_7_days']} confirmed edit(s) in 7 days, last {t['last_edit'] or 'none yet'}"
                      + (f", next {t['next_edit']}" if t["next_edit"] else ""))
                if t["warning"]:
                    print(f"  ⚠ {c.id}: Naukri profile refresh - {t['warning']}")
        elif args.command == "sheet":
            _sync_sheets(settings, [load_candidate(args.candidate, settings)] if args.candidate
                         else load_active_candidates(settings))
        elif args.command == "publish":
            from . import publish as site
            chosen = load_active_candidates(settings)
            _sync_sheets(settings, chosen)   # applied jobs to/from the Google Sheet first (25 Dec 2026)
            if args.to:
                print("built " + ", ".join(site.build_site(settings, chosen, Path(args.to))) + f" in {args.to}")
            else:
                print(site.publish(settings, chosen))
        elif args.command == "login":
            login(settings, load_candidate(args.candidate, settings), args.site)
        else:
            chosen = ([load_candidate(args.candidate, settings)] if args.candidate
                      else load_active_candidates(settings))
            if args.command == "collect":
                collect(settings, chosen, args.read_all, not args.no_naukri, args.days)
            elif args.command == "apply":
                from . import apply_jobs
                for c in chosen:
                    if set(c.prefs.apply.auto_apply_on) & set(apply_jobs.SITES):
                        apply_jobs.run(settings, c, dry_run=args.dry_run, only=args.site)
                    report.write(settings, c)
            elif args.command == "recheck":
                for c in chosen:
                    n, d = recheck_saved(settings, c)
                    print(f"{c.id}: {n} saved jobs scored again, {d} newly dropped; page: {report.write(settings, c)}")
            elif args.command == "copies":
                db = _ad_cache(settings)
                try:
                    n = copies.resolve(Web(settings.rate_limits.page_delay_seconds), db, ROOT,
                                       errors=(Blocked, httpx.HTTPError, ats.Unsupported, KeyError,
                                               IndexError, TypeError, ValueError))
                finally:
                    db.close()
                print(f"{n} ads read from the copies in DATA/{copies.FILE}")
                for c in chosen:
                    saved = [r for r in report.load_rows(settings.output(c.id)) if r.get("source") in copies.NO_AD
                             and not r["dropped"]]      # a dropped title is not worth a search
                    jobs = [ats.Job(source=r["source"], external_id=r["url"], title=r["title"], company=r["company"],
                                    company_country="", location=r["location"], url=r["url"],
                                    also_url=r.get("also_url", "")) for r in saved]
                    db = _ad_cache(settings)
                    try:
                        found = copies.look_up(Web(settings.rate_limits.page_delay_seconds), db, ROOT, jobs,
                                               errors=(Blocked, httpx.HTTPError, KeyError, ValueError))
                    finally:
                        db.close()
                    print(f"{c.id}: {found} of {len(jobs)} Glassdoor/Indeed/LinkedIn jobs read from freehire")
                for c in chosen:
                    n, d = recheck_saved(settings, c)
                    print(f"{c.id}: {n} saved jobs scored again, {d} newly dropped; page: {report.write(settings, c)}")
            elif args.command == "distances":
                from . import distance
                web = Web(settings.rate_limits.page_delay_seconds)
                for c in chosen:
                    n = distance.work_out(c, lambda url: web.get(url).json())
                    print(f"{c.id}: road km worked out for {n} places -> {c.folder / distance.DISTANCES}")
            elif args.command == "report":
                for c in chosen:
                    print(f"{c.id}: {report.write(settings, c)}")
            else:
                check(settings, chosen)
    except ConfigError as e:
        print(f"Config problem in {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
