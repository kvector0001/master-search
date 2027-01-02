"""Easy-apply to the jobs iimjobs and Hirist themselves match to the person (25 Dec 2026, user's request).

A separate script from the jobs page: it does not use the page's scores. It reads the person's own
"My Jobfeed" on each site (jobfeed.py), keeps the jobs that apply on the site itself, are not applied
or tried before, and are in a place the person accepts (Bengaluru or remote: no relocation, P1), and
applies to `per_day` of them a day in total, in the site's own order, with the same one-click runner
as the apply bot (apply_jobs.apply_loop: 1-3 minute gaps, stops on a CAPTCHA or sign-in page).
A job that asks questions is left for the person; questions the tool could not answer are listed in
output/questions_to_answer.csv so the person can add the answers to the preferences.
Every application goes to applied.csv (and from there the page, the phone site and the sheet).
"""
from __future__ import annotations

import csv
import re
import time
from datetime import date

from .score import MIN_RELEVANT
from . import rules, skills
from .apply_jobs import Pick, apply_loop, log_path, read_log, stop_marker
from .config import Candidate, Settings

NOTE = "easy-apply bot (site's own match)"
SITES = ("iimjobs", "hirist")
MAX_TRIES = 15     # jobs opened per run at most, so a run of question jobs cannot go on for hours


SKILLS_MIN_SHARE = 0.75   # the same skills bar as the main auto-pick (2 Jan 2027, user)
SKILL_KINDS = ("stack", "skill", "duty")   # what counts as a skill for "not in the skills list"


def why_skip(j, prefs) -> str:
    """Why a job from the site's own matches is not worth sending, or "" when it is.

    2 Jan 2027 (user): easy-apply had sent Vector a data scientist job (on his never list) and jobs
    built on skills he rated low. So: the person's never list, then their skills list: a skill rated
    -1 at the heart of the job, a must-have rated 1-2, a must-have that is not in the list at all,
    fewer than 3 of their skills rated 3+, or a skills fit under 75%.
    """
    from .score import _dealbreaker
    if hit := _dealbreaker(j.title, j.description or "", prefs):
        return f"never list: {hit}"
    if not prefs.skills:
        return ""
    rated = prefs.rated()
    an = skills.analyse(j.title, j.description or "", rated)
    if an.drop or an.minus:
        return f"built on a skill rated -1 ({an.drop or an.minus[0][0]})"
    if an.gaps:
        return "must-have rated low: " + ", ".join(an.gaps[:3])
    gs = skills.groups()
    # Only must-haves (in the title or stated as a must): a skill merely mentioned is not a reason.
    unrated = [gs[n].name for n, a in an.asked.items()
               if n not in rated and n in gs and gs[n].kind in SKILL_KINDS and a.firm]
    if unrated:
        return "asks skills not in the list: " + ", ".join(sorted(unrated)[:3])
    # The ad must name 3+ of the person's skills rated 3 or higher (29 Dec 2026, user: easy-apply
    # had sent Dynamics, Reltio MDM and telecom roles), the same rule as the main search.
    if an.relevant < MIN_RELEVANT:
        return f"names {an.relevant} of the skills rated 3+ (needs {MIN_RELEVANT})"
    if an.share is None or an.share < SKILLS_MIN_SHARE:
        return f"skills fit {0 if an.share is None else round(an.share * 100)}% (needs {round(SKILLS_MIN_SHARE * 100)}%)"
    return ""


def candidates(jobs, log: list[dict], prefs, skipped: dict | None = None) -> list[Pick]:
    from .apply_jobs import _retry
    last = {r["url"]: r for r in log}
    # Tried before = skip, except a questions job the bot can now answer (one more try).
    tries = {u: sum(1 for r in log if r["url"] == u) for u in last}
    tried = {u for u, r in last.items() if not _retry(r, prefs.apply.answer_questions, prefs, tries[u])
             or sum(x["url"] == u for x in log) > 2}
    out = []
    for j in jobs:
        if j.url in tried or j.apply_how == "company site":
            continue
        if rules.location_bucket(j, prefs) is None:      # needs moving: never (P1)
            continue
        if why := why_skip(j, prefs):
            if skipped is not None:
                skipped[f"{j.title} | {j.company}"] = why
            continue
        out.append(Pick(j.url, j.source, j.title, j.company))
    return out


def questions_file(settings: Settings, c: Candidate) -> int:
    """Questions the bots could not answer, newest first, for the person to answer once."""
    seen: dict[str, dict] = {}
    for r in read_log(log_path(settings, c.id)):
        m = re.search(r'could not answer "(.+?)"', r.get("detail", ""))
        if m and m[1] not in seen:
            seen[m[1]] = {"question": m[1], "first_asked": r["on"], "job": f"{r['title']} | {r['company']}",
                          "site": r["site"], "your answer (add it to skill_years or screening_answers)": ""}
    path = settings.output(c.id) / "questions_to_answer.csv"
    rows = sorted(seen.values(), key=lambda x: x["first_asked"], reverse=True)
    if rows:
        with path.open("w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(rows)
    return len(rows)


def summary(settings: Settings, c: Candidate, per_day: int) -> None:
    """What easy-apply did today, for the end of the window (25 Dec 2026, user's request)."""
    today = date.today().isoformat()
    rows = [r for r in read_log(log_path(settings, c.id)) if r["on"] == today and NOTE in r.get("detail", "")]
    done = [r for r in rows if r["status"] == "Applied"]
    print("")
    print("=" * 70)
    print(f"  EASY-APPLY {c.id}: {len(done)} of {per_day} applied today"
          + (f", {len(rows) - len(done)} left for you (questions or not confirmed)" if len(rows) > len(done) else ""))
    for r in done:
        print(f"    APPLIED  [{r['site']}] {r['title']} | {r['company']}")
    for r in rows:
        if r["status"] != "Applied":
            why = r["detail"].replace(NOTE, "").strip("; ")
            print(f"    NOT SENT [{r['site']}] {r['title']} | {r['company']} - {why[:90]}")
    print("=" * 70)


def run(settings: Settings, c: Candidate, *, per_day: int = 5, dry_run: bool = False, sleep=time.sleep) -> int:
    sites = [s for s in SITES if s in c.prefs.apply.auto_apply_on]
    today = date.today().isoformat()
    if not sites:
        return 0
    if (marker := stop_marker(settings, c.id, today)).is_file() and not dry_run:
        print(f"{c.id}: easy-apply skipped, applying is stopped for today ({marker.read_text(encoding='utf-8').strip()})")
        return 0
    path = log_path(settings, c.id)
    log = read_log(path)
    done_today = sum(1 for r in log if r["on"] == today and r["status"] == "Applied" and NOTE in r.get("detail", ""))
    want = per_day - done_today
    if want <= 0:
        summary(settings, c, per_day)
        return 0
    profile = settings.browser_profile(c.id)
    if not profile.is_dir():
        print(f"{c.id}: no signed-in browser profile; run: python -m jobhunter login {c.id} <site>")
        return 0
    from .collectors import jobfeed
    out = jobfeed.collect(profile, sites, pages=2)
    for site, why in out.stopped.items():
        print(f"  {site}: jobfeed not read - {why}")
    # The two sites' lists, alternating, so both get a share.
    from . import applied_sheet
    sheet = applied_sheet.load(settings, c.id)
    fresh = [j for j in out.jobs if not applied_sheet.has(sheet, j.url, j.company, j.title)]
    skipped: dict[str, str] = {}
    by_site = {s: candidates([j for j in fresh if j.source == s], log, c.prefs, skipped) for s in sites}
    todo = [p for group in zip(*by_site.values()) for p in group]
    longest = max(by_site.values(), key=len, default=[])
    todo += [p for p in longest if p not in todo]
    todo = todo[:MAX_TRIES]
    print(f"{c.id}: easy-apply - {len(out.jobs)} jobs in the sites' own matches, {len(todo)} to try, "
          f"{want} to apply today{' - DRY RUN, nothing is sent' if dry_run else ''}")
    if skipped:
        from collections import Counter
        kinds = Counter(w.split(":")[0].split(" (")[0] for w in skipped.values())
        print(f"  skipped {len(skipped)} as poor fits: " + "; ".join(f"{k} {n}" for k, n in kinds.most_common()))
    if dry_run:
        for p in todo:
            print(f"  [{p.site}] would try: {p.title} | {p.company}")
        return 0
    if not todo:
        return 0
    n = apply_loop(settings, c, todo, log, path, today, sleep=sleep, note=NOTE, want=want)
    summary(settings, c, per_day)
    q = questions_file(settings, c)
    if q:
        print(f"{c.id}: {q} recruiter question(s) the bots could not answer: "
              f"{settings.output(c.id) / 'questions_to_answer.csv'}")
    return n
