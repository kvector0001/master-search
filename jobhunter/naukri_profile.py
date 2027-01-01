"""Naukri profile, once a day, in the person's own signed-in Edge profile (30 Dec 2026, user's request).

Five small steps:
  1. summary: add or take away one full stop at the end of the profile summary and save it
     (the words never change; Naukri counts it as a profile update)
  2. cv: upload the current CV again (cv_variants[0] as a PDF next to the .docx)
  3. recruiter actions: who viewed or contacted the profile
  4. application status: Applied / Viewed / Shortlisted / Not selected for each application
  5. job invites (NVites): jobs a recruiter invited the person to apply to
Steps 1 and 2 are the only changes it makes, and only when apply.profile_refresh is "on", on the days
they are due (apply.profile_edit_days, e.g. every 2-3 days); each is read back from the profile and
logged as confirmed or not in output/naukri_profile_log.csv, the tracker shown on the page. In "check"
(the start) it changes nothing: it opens the pages, reads them, and saves a copy of each page and of
the data Naukri sends to it in logs/naukri_profile/, so the steps can be checked without opening
Naukri. Stops on a sign-in, CAPTCHA or block page (D6), as the apply bot does. Runs only as the
person's own program (Naukri's robots.txt blocks AI assistants): by hand or from Task Scheduler.
"""
from __future__ import annotations

import csv
import json
import random
import re
from datetime import date, datetime, timedelta
from pathlib import Path

from .collectors.naukri import BASE, _wall
from .config import Candidate, Settings

PAGES = {
    "profile": BASE + "/mnjuser/profile",
    "recruiter actions": BASE + "/mnjuser/homepage",     # the home page shows recruiter actions and its link
    "application status": BASE + "/myapply/historypage",
    "job invites": BASE + "/mnjuser/inbox",
}


LOG = "naukri_profile_log.csv"      # in the person's output folder: one row per run (the tracker)
LOG_HEAD = ["date", "mode", "edited", "summary", "cv", "recruiter actions", "application status",
            "job invites", "next edit on"]


def log_rows(settings: Settings, cid: str) -> list[dict]:
    path = settings.output(cid) / LOG
    if not path.is_file():
        return []
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def _log(settings: Settings, cid: str, row: dict) -> None:
    path = settings.output(cid) / LOG
    path.parent.mkdir(parents=True, exist_ok=True)
    new = not path.is_file()
    with path.open("a", encoding="utf-8-sig" if new else "utf-8", newline="") as f:
        w = csv.DictWriter(f, LOG_HEAD)
        if new:
            w.writeheader()
        w.writerow({k: row.get(k, "") for k in LOG_HEAD})


def next_edit(settings: Settings, cid: str) -> date | None:
    """The day the next edits are due: None = due now (never edited, or the last try was not confirmed)."""
    for r in reversed(log_rows(settings, cid)):
        if r.get("edited") == "yes" and r.get("next edit on"):
            return date.fromisoformat(r["next edit on"])
        if r.get("edited") == "tried":
            return None
    return None


def tracker(settings: Settings, c: Candidate, today: date | None = None) -> dict:
    """What the page and the morning run show: is the profile really being refreshed?"""
    today = today or date.today()
    ap = getattr(c.prefs, "apply", None)
    if ap is None:                      # a person with no apply settings: nothing to track
        return {}
    rows = log_rows(settings, c.id)
    edits = [date.fromisoformat(r["date"]) for r in rows if r.get("edited") == "yes"]
    due = next_edit(settings, c.id)
    mode = ap.profile_refresh
    on_since = next((date.fromisoformat(r["date"]) for r in rows if r.get("mode") == "on"), None)
    warn = ""
    if mode == "on":
        last = max(edits) if edits else None
        gap = ap.profile_edit_days[1]
        if rows and rows[-1].get("edited") == "tried":
            warn = f"the last edit on {rows[-1]['date']} was not confirmed: {rows[-1].get('summary', '')}; {rows[-1].get('cv', '')}"
        elif last and (today - last).days > gap + 1:
            warn = f"no confirmed edit since {last:%d %b} (due every {ap.profile_edit_days[0]}-{gap} days)"
        elif not last and on_since and (today - on_since).days > 1:
            warn = f"switched on {on_since:%d %b}, no confirmed edit yet"
        elif rows and date.fromisoformat(rows[-1]["date"]) < today - timedelta(days=2):
            warn = f"the profile step has not run since {rows[-1]['date']}"
    return {"mode": mode, "every": list(ap.profile_edit_days),
            "last_run": rows[-1]["date"] if rows else "", "last_edit": max(edits).isoformat() if edits else "",
            "edits_7_days": sum((today - d).days < 7 for d in edits), "next_edit": due.isoformat() if due else "",
            "warning": warn, "recent": rows[-7:]}


def _folder(settings: Settings) -> Path:
    f = settings.runtime_dir / "logs" / "naukri_profile"
    f.mkdir(parents=True, exist_ok=True)
    return f


def _cv_pdf(c: Candidate) -> Path | None:
    """The PDF next to the first role's CV (the main CV), else any PDF in cv/."""
    roles = getattr(c.prefs, "roles", {}) or {}
    for role in (roles.values() if isinstance(roles, dict) else roles):
        pdf = (c.folder / role.cv).with_suffix(".pdf")
        if pdf.is_file():
            return pdf
    return next(iter(sorted((c.folder / "cv").glob("*.pdf"))), None)


def _text(page) -> str:
    try:
        return " ".join(page.inner_text("body").split())
    except Exception:
        return ""


def _headline(page, mode: str) -> str:
    """Toggle one full stop at the end of the profile summary (31 Dec 2026: Naukri's new profile page
    has no separate resume-headline box; the summary is the text block it shows). '' if not done."""
    box = page.locator("#profile-section-profile-summary").first
    if not box.count():
        return "profile summary section not found"
    edit = box.locator("span.cursor-pointer").first
    if not edit.count():
        return "profile summary edit button not found"
    if mode != "on":
        return "check only: profile summary and its edit button found, nothing changed"
    edit.click()
    page.wait_for_timeout(random.randint(1500, 2500))
    area = page.locator("textarea").first
    if not area.count():
        return "headline text box not found"
    old = area.input_value()
    new = old[:-1] if old.endswith(".") else old + "."
    area.fill(new)
    page.wait_for_timeout(random.randint(800, 1500))
    save = page.locator("button:has-text('Save')").first
    if not save.count():
        return "headline Save button not found"
    save.click()
    page.wait_for_timeout(3000)
    return "saved: a full stop " + ("taken away" if old.endswith(".") else "added")


def _summary_ends_with_stop(page) -> bool | None:
    box = page.locator("#profile-section-profile-summary").first
    if not box.count():
        return None
    text = " ".join(box.inner_text().split())
    return text.rstrip().endswith(".")


def _cv(page, mode: str, pdf: Path | None) -> str:
    if not pdf:
        return "no PDF of the CV found"
    # input#resume, not the first file box: that one is the profile photo (31 Dec 2026)
    upload = page.locator("input#resume[type=file]").first
    if not upload.count():
        return "CV upload box not found"
    if mode != "on":
        return f"check only: CV upload box found, {pdf.name} not uploaded"
    upload.set_input_files(str(pdf))
    page.wait_for_timeout(6000)
    return f"sent: {pdf.name}"


def _cv_dated_today(page) -> bool:
    """Naukri shows 'Uploaded on dd/mm/yyyy' under the CV."""
    return f"uploaded on {date.today():%d/%m/%Y}" in _text(page).lower()


def run(settings: Settings, c: Candidate, mode: str) -> list[str]:
    """mode 'on' makes the two edits only when they are due (profile_edit_days); other days the
    pages are read as in 'check'. Every run adds a row to the tracker (naukri_profile_log.csv)."""
    due = next_edit(settings, c.id)
    edit_now = mode == "on" and (due is None or due <= date.today())
    edit_mode = "on" if edit_now else "check"
    result = {"date": date.today().isoformat(), "mode": mode, "edited": "no"}
    if mode == "on" and not edit_now:
        result["next edit on"] = due.isoformat()
    from playwright.sync_api import Error as PlaywrightError
    from playwright.sync_api import sync_playwright

    folder, stamp, lines = _folder(settings), datetime.now().strftime("%Y%m%d_%H%M"), []
    seen_json: dict[str, list] = {}

    def grab(resp):
        try:
            if "json" in (resp.headers.get("content-type") or "") and "naukri.com" in resp.url:
                seen_json.setdefault(current[0], []).append({"url": resp.url.split("?")[0], "data": resp.json()})
        except Exception:
            pass

    current = [""]
    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(str(settings.browser_profile(c.id)), channel="msedge",
                                                   headless=False, no_viewport=True)
        try:
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            page.on("response", grab)
            for step, url in PAGES.items():
                current[0] = step
                try:
                    page.goto(url, wait_until="domcontentloaded")
                    page.wait_for_timeout(random.randint(4000, 7000))
                except PlaywrightError as e:
                    lines.append(f"{step}: page did not open ({(str(e).splitlines() or ['error'])[0][:120]})")
                    continue
                if why := _wall(page):
                    lines.append(f"stopped: {why}. Nothing was bypassed; sign in with the login command if asked.")
                    result["summary"] = result.get("summary") or f"stopped: {why}"
                    if edit_now and result["edited"] == "no":
                        result["edited"] = "tried"
                    break
                slug = step.replace(" ", "_")
                (folder / f"{c.id}_{stamp}_{slug}.html").write_text(page.content(), encoding="utf-8")
                if step == "profile":
                    if mode == "on" and not edit_now:
                        result["summary"] = result["cv"] = f"not due (next edit {due:%d %b})"
                        lines.append(f"1-2. profile edits not due today: next on {due:%d %b}")
                    else:
                        before = _summary_ends_with_stop(page)
                        r1 = _headline(page, edit_mode)
                        page.goto(url, wait_until="domcontentloaded")
                        page.wait_for_timeout(random.randint(3000, 5000))
                        r2 = _cv(page, edit_mode, _cv_pdf(c))
                        if edit_now:
                            page.goto(url, wait_until="domcontentloaded")      # read back what Naukri kept
                            page.wait_for_timeout(random.randint(4000, 6000))
                            after = _summary_ends_with_stop(page)
                            ok1 = r1.startswith("saved") and before is not None and after is not None and after != before
                            ok2 = r2.startswith("sent") and _cv_dated_today(page)
                            r1 += " - confirmed on the profile" if ok1 else " - NOT confirmed (the profile shows no change)"
                            r2 += " - confirmed (Uploaded on today)" if ok2 else " - NOT confirmed (upload date unchanged)"
                            (folder / f"{c.id}_{stamp}_profile_after.html").write_text(page.content(), encoding="utf-8")
                            result["edited"] = "yes" if ok1 or ok2 else "tried"
                            if ok1 or ok2:
                                lo, hi = c.prefs.apply.profile_edit_days
                                result["next edit on"] = (date.today() + timedelta(days=random.randint(lo, hi))).isoformat()
                        result["summary"], result["cv"] = r1, r2
                        lines += ["1. " + r1, "2. " + r2]
                elif step == "recruiter actions":
                    link = page.locator("a:has-text('Recruiter actions'), a[href*='recruiter']").first
                    if link.count():
                        current[0] = "recruiter actions list"
                        link.click()
                        page.wait_for_timeout(random.randint(4000, 6000))
                        (folder / f"{c.id}_{stamp}_recruiter_actions_list.html").write_text(page.content(), encoding="utf-8")
                    m = re.search(r"(\d+)\s*Recruiter actions", _text(page), re.I)
                    lines.append("3. recruiter actions: " + (f"{m[1]} shown" if m else "page read (see the saved copy)"))
                    result["recruiter actions"] = lines[-1].split(": ", 1)[1]
                elif step == "application status":
                    m = re.search(r"(\d+)\s*(?:Updates|applications)", _text(page), re.I)
                    lines.append("4. application status: " + (f"{m[1]} updates" if m else "page read (see the saved copy)"))
                    result["application status"] = lines[-1].split(": ", 1)[1]
                else:
                    lines.append("5. job invites: page read (see the saved copy)")
                    result["job invites"] = lines[-1].split(": ", 1)[1]
                page.wait_for_timeout(random.randint(2000, 4000))
        finally:
            (folder / f"{c.id}_{stamp}_data.json").write_text(json.dumps(seen_json, ensure_ascii=False)[:3_000_000],
                                                             encoding="utf-8")
            try:
                ctx.close()
            except PlaywrightError:
                pass
    (folder / f"{c.id}_last_run.txt").write_text(date.today().isoformat() + "\n" + "\n".join(lines), encoding="utf-8")
    _log(settings, c.id, result)
    return lines
