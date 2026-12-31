"""Naukri profile, once a day, in the person's own signed-in Edge profile (30 Dec 2026, user's request).

Five small steps:
  1. summary: add or take away one full stop at the end of the profile summary and save it
     (the words never change; Naukri counts it as a profile update)
  2. cv: upload the current CV again (cv_variants[0] as a PDF next to the .docx)
  3. recruiter actions: who viewed or contacted the profile
  4. application status: Applied / Viewed / Shortlisted / Not selected for each application
  5. job invites (NVites): jobs a recruiter invited the person to apply to
Steps 1 and 2 are the only changes it makes, and only when apply.profile_refresh is "on". In "check"
(the start) it changes nothing: it opens the pages, reads them, and saves a copy of each page and of
the data Naukri sends to it in logs/naukri_profile/, so the steps can be checked without opening
Naukri. Stops on a sign-in, CAPTCHA or block page (D6), as the apply bot does. Runs only as the
person's own program (Naukri's robots.txt blocks AI assistants): by hand or from Task Scheduler.
"""
from __future__ import annotations

import json
import random
import re
from datetime import date, datetime
from pathlib import Path

from .collectors.naukri import BASE, _wall
from .config import Candidate, Settings

PAGES = {
    "profile": BASE + "/mnjuser/profile",
    "recruiter actions": BASE + "/mnjuser/homepage",     # the home page shows recruiter actions and its link
    "application status": BASE + "/myapply/historypage",
    "job invites": BASE + "/mnjuser/inbox",
}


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
    return "headline updated (a full stop " + ("taken away)" if old.endswith(".") else "added)")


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
    t = _text(page).lower()
    return f"CV uploaded ({pdf.name})" if re.search(r"success|uploaded|updated", t) else \
        f"CV sent ({pdf.name}), no confirmation seen"


def run(settings: Settings, c: Candidate, mode: str) -> list[str]:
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
                    break
                slug = step.replace(" ", "_")
                (folder / f"{c.id}_{stamp}_{slug}.html").write_text(page.content(), encoding="utf-8")
                if step == "profile":
                    lines.append("1. " + _headline(page, mode))
                    page.goto(url, wait_until="domcontentloaded")
                    page.wait_for_timeout(random.randint(3000, 5000))
                    lines.append("2. " + _cv(page, mode, _cv_pdf(c)))
                elif step == "recruiter actions":
                    link = page.locator("a:has-text('Recruiter actions'), a[href*='recruiter']").first
                    if link.count():
                        current[0] = "recruiter actions list"
                        link.click()
                        page.wait_for_timeout(random.randint(4000, 6000))
                        (folder / f"{c.id}_{stamp}_recruiter_actions_list.html").write_text(page.content(), encoding="utf-8")
                    m = re.search(r"(\d+)\s*Recruiter actions", _text(page), re.I)
                    lines.append("3. recruiter actions: " + (f"{m[1]} shown" if m else "page read (see the saved copy)"))
                elif step == "application status":
                    m = re.search(r"(\d+)\s*(?:Updates|applications)", _text(page), re.I)
                    lines.append("4. application status: " + (f"{m[1]} updates" if m else "page read (see the saved copy)"))
                else:
                    lines.append("5. job invites: page read (see the saved copy)")
                page.wait_for_timeout(random.randint(2000, 4000))
        finally:
            (folder / f"{c.id}_{stamp}_data.json").write_text(json.dumps(seen_json, ensure_ascii=False)[:3_000_000],
                                                             encoding="utf-8")
            try:
                ctx.close()
            except PlaywrightError:
                pass
    (folder / f"{c.id}_last_run.txt").write_text(date.today().isoformat() + "\n" + "\n".join(lines), encoding="utf-8")
    return lines
