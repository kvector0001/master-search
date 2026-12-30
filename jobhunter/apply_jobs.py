"""Apply to the jobs the person picked on the jobs page: Naukri, iimjobs, Hirist (decisions D1, D3).

Only jobs in the apply list the person saved from the page ("Save apply list" -> Downloads),
and only on sites listed in the candidate's `apply.auto_apply_on`. Never more than
`apply.daily_apply_cap` a day per site, with random 1-3 minute gaps, in the candidate's own
signed-in Edge profile. Stops all applying for the day at the first CAPTCHA, sign-in page or
refusal (D6). iimjobs and Hirist belong to Info Edge, like Naukri: their terms forbid crawling and
getting round their bot checks, so this opens only the picked jobs and never works around a check.

Version 1 applies only where the site takes the application in one click. A job with recruiter
questions or one that sends you to the company site is marked "Needs input" for the person to
finish; the question page is saved to logs/. Since 23 Dec 2026 (D3 revised) Naukri's apply chat can be
answered from the preferences (`apply.answer_questions`, answers.py): fixed facts only, stopping at the
first question it cannot answer; "check" logs the answers it would give and sends nothing.
Each job is applied to at most once: applied.csv in the candidate's output folder is the record.
Claude does not run this (Naukri's robots.txt bars AI agents): Task Scheduler or the person does.
"""
from __future__ import annotations

import csv
import json
import random
import re
import time
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

from .collectors.naukri import _wall as _naukri_wall
from . import answers, signin
from .config import Candidate, Settings

GAP_SECONDS = (60, 180)
LOG_COLUMNS = ["url", "site", "title", "company", "status", "on", "detail"]
APPLIED, NEEDS_INPUT, WOULD_APPLY = "Applied", "Needs input", "Would apply (dry run)"


@dataclass(frozen=True)
class Site:
    hosts: tuple[str, ...]
    apply: str        # the apply button's name (regex)
    applied: str      # the button once applied
    elsewhere: str    # the button that sends you to the employer's own site


SITES = {
    "naukri": Site(("www.naukri.com",), r"^\s*apply\s*$", r"^\s*applied\s*$", r"apply on company site"),
    "iimjobs": Site(("www.iimjobs.com",), r"^\s*apply( now)?\s*$", r"^\s*applied\s*$",
                    r"apply on company (site|website)|apply externally"),
    "hirist": Site(("www.hirist.com", "www.hirist.tech"), r"^\s*apply( now)?\s*$", r"^\s*applied\s*$",
                   r"apply on company (site|website)|apply externally"),
}


@dataclass
class Pick:
    url: str
    site: str
    title: str = ""
    company: str = ""


def site_of(url: str) -> str | None:
    host = re.sub(r"^https://([^/]+)/.*$", r"\1", url) if url.startswith("https://") else ""
    return next((name for name, s in SITES.items() if host in s.hosts), None)


def downloads() -> Path:
    return Path.home() / "Downloads"


def page_key(settings: Settings, candidate_id: str) -> str:
    """A random key written into the candidate's own jobs page and into every apply list it saves.
    An apply list without it (e.g. dropped into Downloads by some other web page) is ignored."""
    import secrets
    path = settings.output(candidate_id) / ".page_key"
    if not path.is_file():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(secrets.token_urlsafe(24), encoding="utf-8")
    return path.read_text(encoding="utf-8").strip()


def apply_list(candidate_id: str, folder: Path | None = None,
               key: str | None = None) -> tuple[Path | None, list[Pick], set[str]]:
    """(file, picks, vetoed links) from the newest apply list saved from the candidate's jobs page.

    Links to other sites are ignored. "skip" lists auto-picks the person said not to apply to.
    """
    files = sorted((folder or downloads()).glob(f"apply_list_{candidate_id}_*.json"),
                   key=lambda p: p.stat().st_mtime, reverse=True)
    if not files:
        return None, [], set()
    data = json.loads(files[0].read_text(encoding="utf-8"))
    if data.get("candidate") != candidate_id:
        return files[0], [], set()
    if key is not None and data.get("key") != key:
        print(f"{candidate_id}: {files[0].name} was not saved from your own jobs page (key missing or "
              "wrong), so it is ignored. Reload jobs.html and click Save apply list again.")
        return files[0], [], set()
    picks = [Pick(j["url"], site, j.get("title", ""), j.get("company", ""))
             for j in data.get("jobs", []) if (site := site_of(str(j.get("url", ""))))]
    return files[0], picks, {str(u) for u in data.get("skip", [])}


def auto_picks(settings: Settings, candidate_id: str, today: str, vetoed: set[str]) -> list[Pick]:
    """Today's jobs the collect run tagged for auto-apply (mode on), minus those vetoed."""
    path = settings.output(candidate_id) / f"jobs_{today}.csv"
    if not path.is_file():
        return []
    with path.open(encoding="utf-8-sig", newline="") as f:
        rows = [r for r in csv.DictReader(f) if r.get("auto_pick") == "on" and r["url"] not in vetoed]
    return [Pick(r["url"], site, r.get("title", ""), r.get("company", ""))
            for r in rows if (site := site_of(r["url"]))]


def _wall(page) -> str:
    """Sign-in, CAPTCHA or bot-check page ('' when the page is usable). Never solved (D6)."""
    if why := _naukri_wall(page):
        return why.replace("Naukri", "The site")
    try:
        if page.locator("iframe[src*='challenges.cloudflare.com'], iframe[src*='hcaptcha'], "
                        "iframe[src*='recaptcha'], .h-captcha, .cf-turnstile").count():
            return "The site showed a bot check"
        if re.search(r"verify you are human|are you a robot|unusual traffic|too many requests",
                     page.inner_text("body")[:3000], re.I):
            return "The site showed a bot check"
    except Exception:
        return ""
    return ""


def stop_marker(settings: Settings, candidate_id: str, day: str) -> Path:
    """Written when a site shows a sign-in or bot check: no more applying that day, by any route."""
    return settings.output(candidate_id) / f"apply_stopped_{day}.txt"


def log_path(settings: Settings, candidate_id: str) -> Path:
    return settings.output(candidate_id) / "applied.csv"


def read_log(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    with path.open(encoding="utf-8-sig", newline="") as f:
        return [{**{k: "" for k in LOG_COLUMNS}, **r} for r in csv.DictReader(f)]


def write_log(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, LOG_COLUMNS, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)


def _retry(row: dict, answering: str, prefs=None, tries: int = 0) -> bool:
    """A Naukri questions job the bot may take again now that it answers questions (23 Dec 2026)."""
    d = re.sub(r"^easy-apply bot \(site's own match\); ", "", row.get("detail") or "")
    # 30 Dec 2026: a job that stopped on a question the person has since answered in the preferences
    # is tried again (at most 4 tries in all).
    q = re.match(r'recruiter questions: could not answer "(.+?)"', d)
    if q and prefs is not None and answering == "on" and tries < 4 and row["status"] == NEEDS_INPUT:
        return answers.answer(q[1], [], prefs) is not None
    # Hirist / iimjobs screening forms are answered too since 26 Dec 2026.
    return row["status"] == NEEDS_INPUT and (row.get("site") or "naukri") in ("naukri", "hirist", "iimjobs") and (
        answering != "off" and d.startswith(("recruiter questions: open the job",
                                             "answered 0 recruiter question"))   # 23 Dec 7 pm: chat not seen
        or answering == "on" and "(check only" in d)


def to_do(picks: list[Pick], log: list[dict], cap: int, today: str, sites: list[str],
          answering: str = "off", prefs=None) -> list[Pick]:
    """Picks not yet applied to, on allowed sites, within what is left of each site's cap today.

    Needs-input jobs are not retried (the person finishes them by hand), except recruiter-question
    jobs once the bot answers questions: once in check mode, once more when it is switched on.
    """
    last = {r["url"]: r for r in log}
    tries = {u: sum(1 for r in log if r["url"] == u) for u in last}
    done = {u for u, r in last.items() if r["status"] in (APPLIED, NEEDS_INPUT)
            and not _retry(r, answering, prefs, tries[u])}
    done |= {r["url"] for r in log if r["status"] == APPLIED}
    # Only applications actually sent count: "already applied on Naukri" rows (detail set) do not.
    used = {s: sum(1 for r in log if r["status"] == APPLIED and not r.get("detail") and r["on"] == today
                   and (r["site"] or "naukri") == s) for s in SITES}
    out = []
    for p in dict((p.url, p) for p in picks).values():
        if p.site in sites and p.url not in done and used[p.site] < cap:
            used[p.site] += 1
            out.append(p)
    return out


def outcome(site: str, button: str, after: str = "") -> tuple[str, str]:
    """(status, detail) from the job page's apply button and, after clicking, the page text."""
    s, b = SITES[site], button.strip()
    if re.search(s.applied, b, re.I):
        return APPLIED, "already applied on " + site.title()
    if re.search(s.elsewhere, b, re.I):
        return NEEDS_INPUT, f"{site.title()} sends this one to the company's own site: apply there"
    if not re.search(s.apply, b, re.I):
        return NEEDS_INPUT, "no apply button found on the job page"
    if not after:
        return WOULD_APPLY, ""
    text = after.lower()
    if DONE.search(text):
        return APPLIED, ""
    if re.search(r"recruiter'?s? questions?|answer (a few|the following|these|some) questions|"
                 r"chatbot|screening questions?|questionnaire", text):
        return NEEDS_INPUT, "recruiter questions: open the job, answer and submit"
    return NEEDS_INPUT, "could not confirm the application: open the job and check"


def run(settings: Settings, c: Candidate, *, dry_run: bool = False, only: str | None = None,
        sleep=time.sleep) -> int:
    """Apply to today's share of the picks. Returns how many were applied to."""
    sites = [s for s in c.prefs.apply.auto_apply_on if s in SITES and (not only or s == only)]
    today = date.today().isoformat()
    source, picks, vetoed = apply_list(c.id, key=page_key(settings, c.id))
    picks = [p for p in picks if p.url not in vetoed]
    from . import applied_sheet       # never a job already in the Applied Jobs sheet (25 Dec 2026)
    sheet = applied_sheet.load(settings, c.id)
    picks = [p for p in picks if not applied_sheet.has(sheet, p.url, p.company, p.title)]
    mine = len(picks)
    if c.prefs.apply.auto_pick.mode == "on":
        picks += auto_picks(settings, c.id, today, vetoed)
    if (marker := stop_marker(settings, c.id, today)).is_file() and not dry_run:
        print(f"{c.id}: applying is stopped for today ({marker.read_text(encoding='utf-8').strip()}). "
              f"Try again tomorrow; delete {marker} only after checking the site by hand.")
        return 0
    if not picks:
        print(f"{c.id}: nothing to apply to (no apply list in {downloads()} and no auto-picks today).")
        return 0
    path = log_path(settings, c.id)
    log = read_log(path)
    cap = c.prefs.apply.daily_apply_cap
    todo = to_do(picks, log, cap, today, sites, c.prefs.apply.answer_questions, c.prefs)
    print(f"{c.id}: {mine} picked by you{f' in {source.name}' if source else ''}, "
          f"{len(picks) - mine} auto-picked, {len(todo)} to do now on "
          f"{', '.join(sites) or 'no site'} (cap {cap} a day per site)"
          f"{' - DRY RUN, nothing is sent' if dry_run else ''}")
    if not todo:
        return 0
    return apply_loop(settings, c, todo, log, path, today, dry_run=dry_run, sleep=sleep)


def apply_loop(settings: Settings, c: Candidate, todo: list[Pick], log: list[dict], path: Path, today: str, *,
               dry_run: bool = False, sleep=time.sleep, note: str = "", want: int | None = None) -> int:
    """Open each job in the person's own Edge profile and apply where the site takes it in one click.
    note: added to the record of each job (e.g. which script applied); want: stop after this many applied."""
    profile = settings.browser_profile(c.id)
    if not profile.is_dir():
        print(f"{c.id}: no signed-in browser profile. Run: python -m jobhunter login {c.id} <site>")
        return 0
    from playwright.sync_api import Error as PlaywrightError
    from playwright.sync_api import sync_playwright

    applied, stopped = 0, ""
    with sync_playwright() as p:
        try:
            ctx = p.chromium.launch_persistent_context(str(profile), channel="msedge", headless=False,
                                                       no_viewport=True)
        except PlaywrightError as e:
            print(f"{c.id}: could not open the browser profile (is the search or another apply using it, "
                  f"or an Edge window from 'login' still open?). Nothing sent. {str(e).splitlines()[0][:120]}")
            return 0
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        blank = 0       # job pages in a row with no apply button: likely a changed or blocked site
        try:
            for n, pick in enumerate(todo):
                if want is not None and applied >= want:
                    break
                if n:
                    sleep(random.uniform(*GAP_SECONDS))
                try:
                    page.goto(pick.url, wait_until="domcontentloaded")
                    page.wait_for_timeout(3000)
                except PlaywrightError as e:
                    print(f"  could not open {pick.url}: {str(e).splitlines()[0][:100]}")
                    continue
                if why := _wall(page):
                    stopped = f"{pick.site}: {why}"
                    break
                site = SITES[pick.site]
                after, clicked_wall = "", ""
                try:
                    button, control = _button(page, site, wait_ms=10000)
                    if re.search(site.apply, button, re.I) and not re.search(site.applied + "|" + site.elsewhere,
                                                                             button, re.I) and not dry_run:
                        control.click(timeout=15000)
                        page.wait_for_timeout(6000)
                        if why := _wall(page):
                            clicked_wall = why
                        else:
                            after = page.inner_text("body")[:20000]
                            # Some sites only turn the button into "Applied".
                            now, _ = _button(page, site)
                            if re.search(site.applied, now, re.I):
                                after += "\napplied successfully"
                    status, detail = outcome(pick.site, button, after)
                except PlaywrightError as e:
                    status, detail = NEEDS_INPUT, f"page error, check by hand ({str(e).splitlines()[0][:80]})"
                mode = c.prefs.apply.answer_questions
                if (status == NEEDS_INPUT and "questions" in detail and pick.site == "naukri"
                        and mode != "off" and not clicked_wall):
                    status, detail = _chat(page, site, c.prefs, mode, pick.site)
                elif (status == NEEDS_INPUT and "questions" in detail and pick.site in ("hirist", "iimjobs")
                        and mode != "off" and not clicked_wall):
                    status, detail = _form(page, c.prefs, mode)
                if clicked_wall:
                    status, detail = NEEDS_INPUT, f"clicked Apply, then a sign-in or check page: check by hand"
                    stopped = f"{pick.site}: {clicked_wall}"
                blank = blank + 1 if "no apply button" in detail else 0
                if status == NEEDS_INPUT and ("questions" in detail or "no apply button" in detail
                                              or "could not confirm" in detail):
                    _save_page(settings, c.id, pick, page)    # to see later why, without opening the site
                print(f"  [{pick.site}] {status}: {pick.title} | {pick.company}{' - ' + detail if detail else ''}")
                if status == WOULD_APPLY:
                    continue
                applied += status == APPLIED and not detail
                log.append({"url": pick.url, "site": pick.site, "title": pick.title, "company": pick.company,
                            "status": status, "on": today,
                            "detail": "; ".join(x for x in (note, detail) if x)})
                write_log(path, log)   # after every job, so a crash never causes a second application
                if stopped:
                    break
                if blank >= 2:
                    stopped = f"{pick.site}: two job pages in a row with no apply button (site changed or blocking?)"
                    break
        finally:
            try:
                ctx.close()
            except PlaywrightError:
                pass
    if stopped and not dry_run and signin.is_sign_in_wall(stopped):
        signin.record(settings, c.id, stopped.split(":")[0], signin.SIGNED_OUT, "found by the apply run")
    if stopped and not dry_run:
        marker = stop_marker(settings, c.id, today)
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text(stopped + "\n", encoding="utf-8")
    if stopped:
        print(f"{c.id}: STOPPED for today: {stopped}. Nothing more is sent until tomorrow; if it "
              f"repeats, open the site in the profile by hand (python -m jobhunter login {c.id} <site>).")
    print(f"{c.id}: {applied} applied now. Record: {path}")
    return applied



FORM_Q = ".screening-question-container"


def _form(page, prefs, mode: str) -> tuple[str, str]:
    """Hirist / iimjobs "Job Application Screening": every question on one page (26 Dec 2026).
    Answers come from the preferences only (answers.py); answers the site prefilled from the profile are
    kept. A mandatory question without an answer leaves the job to the person; nothing is sent."""
    from playwright.sync_api import Error as PlaywrightError
    try:
        page.wait_for_selector(FORM_Q, timeout=8000)
    except PlaywrightError:
        return NEEDS_INPUT, "recruiter questions: open the job, answer and submit"
    blocks = page.locator(FORM_Q)
    plan, done = [], []
    for i in range(blocks.count()):
        b = blocks.nth(i)
        q = re.sub(r"^\s*\d+\.\s*", "", b.locator(".question-text").first.inner_text()).strip()
        must = b.locator(".mandatory-question").count() > 0
        box = b.locator("input[type=number], input[type=text], textarea")
        pills, radios = b.locator("button.pill-option"), b.locator("input[type=radio]")
        if (box.count() and box.first.input_value().strip()) or b.locator("button.pill-option.selected").count() \
                or b.locator("input[type=radio]:checked, input[type=checkbox]:checked").count():
            done.append(f"{q} -> (prefilled)")
            continue
        opts = [x.strip() for x in (pills.all_inner_texts() if pills.count() else
                                    b.locator("label").all_inner_texts() if radios.count() else [])]
        ans = answers.answer(q, opts, prefs)
        if ans is None:
            if must:
                return NEEDS_INPUT, (f'recruiter questions: could not answer "{q}"'
                                     + (f" (answered: {'; '.join(done)[:200]})" if done else "") + ": finish by hand")
            continue
        plan.append((b, q, ans, box, pills, radios))
        done.append(f"{q} -> {ans}")
    if mode == "check":
        return NEEDS_INPUT, "(check only, nothing sent): would answer " + "; ".join(done)[:400]
    try:
        for b, q, ans, box, pills, radios in plan:
            if box.count():
                kind = box.first.get_attribute("type") or ""
                value = (re.search(r"\d+(?:\.\d+)?", ans) or [ans])[0] if kind == "number" else ans
                box.first.fill(str(value))
            elif pills.count():
                b.locator("button.pill-option", has_text=ans).first.click()
            elif radios.count():
                b.locator("label", has_text=ans).first.click()
            page.wait_for_timeout(int(random.uniform(400, 1200)))
        submit = page.get_by_role("button", name=re.compile(r"submit application", re.I))
        if not submit.count() or not submit.first.is_enabled():
            return NEEDS_INPUT, "answered the questions but Submit stayed off: open the job and check"
        submit.first.click()
        page.wait_for_timeout(6000)
    except PlaywrightError as e:
        return NEEDS_INPUT, f"recruiter questions: page error ({str(e).splitlines()[0][:80]}): finish by hand"
    text = page.inner_text("body")[:20000]
    if DONE.search(text) or "application successful" in text.lower():
        return APPLIED, ""
    return NEEDS_INPUT, f"answered {len(plan)} question(s) but could not confirm: open the job and check"


CHAT = "._chatBotContainer"
DONE = re.compile(r"successfully applied|you have applied|application (has been )?(sent|submitted)|"
                  r"applied successfully|\bapplied to [\"“]|apply confirmation", re.I)
# 30 Dec 2026: after the last question Naukri opens an "Apply Confirmation" page ('Applied to "<title>"');
# the bot had logged those as "could not confirm" (Caterpillar MineStar, 24 Dec, was applied).


def _chat_state(page) -> tuple[str, list[str]]:
    """The newest bot message on Naukri's apply chat and the option labels under it, if any."""
    msgs = page.locator(f"{CHAT} li.botItem .botMsg")
    last = msgs.nth(msgs.count() - 1).inner_text().strip() if msgs.count() else ""
    labels = page.locator(f"{CHAT} .singleselect-radiobutton-container label, {CHAT} .multicheckboxes-container label")
    return last, [labels.nth(i).inner_text().strip() for i in range(labels.count())]


def _chat(page, site: Site, prefs, mode: str, site_name: str, max_q: int = 12) -> tuple[str, str]:
    """Answer the recruiter's questions from the preferences; (status, detail) for the log."""
    said: list[str] = []
    for _ in range(max_q):
        # The chat's outer box has no size of its own: look for its messages instead.
        if not page.locator(f"{CHAT} li.botItem .botMsg").count():
            break
        if DONE.search(page.inner_text("body")[:20000]):
            break
        question, options = _chat_state(page)
        reply = answers.answer(question, options, prefs)
        if reply is None:      # 23 Dec 2026 (user): skip a question it cannot answer when skipping is offered
            reply = next((o for o in options if re.fullmatch(r"\s*skip( this question)?\s*", o, re.I)), None)
        if reply is None:
            done = "; ".join(said)
            return NEEDS_INPUT, (f"recruiter questions: could not answer \"{question[:90]}\""
                                 f"{f' (answered: {done[:150]})' if done else ''}: finish by hand")
        said.append(f"{question[:60]} -> {reply}")
        if mode == "check":
            return NEEDS_INPUT, f"recruiter questions (check only, nothing sent): would answer {said[-1]}"
        if options:
            page.locator(f"{CHAT} label").filter(has_text=re.compile(rf"^\s*{re.escape(reply)}\s*$")).first.click()
        else:
            box = page.locator(f"{CHAT} .textArea[contenteditable=true]").first
            box.click()
            page.keyboard.type(reply, delay=random.randint(60, 140))
        page.wait_for_timeout(random.randint(700, 1500))
        page.locator(f"{CHAT} .sendMsg").first.click()
        page.wait_for_timeout(random.randint(2500, 4000))
        if _chat_state(page)[0] == question:          # the chat did not move on: leave it to the person
            return NEEDS_INPUT, f"recruiter questions: the chat did not take \"{reply}\" for \"{question[:80]}\""
    print("    answered: " + " | ".join(said))
    page.wait_for_timeout(3000)
    after = page.title() + "\n" + page.inner_text("body")[:20000]
    if "saveApply" in page.url or "apply-confirmation" in page.url.lower():
        after += "\napplied successfully"
    now, _ = _button(page, site)
    if re.search(site.applied, now, re.I):
        after += "\napplied successfully"
    status, detail = outcome(site_name, "Apply", after)
    if status == APPLIED:
        return APPLIED, ""
    return NEEDS_INPUT, f"answered {len(said)} recruiter question(s) but could not confirm: open the job and check"


def _button(page, site: Site, wait_ms: int = 0):
    """(text, element) of the applied, apply-elsewhere or apply control; ('', None) when none.

    wait_ms: keep looking this long, for pages that draw the button late (23 Dec 2026: several
    Naukri pages had no button 3 s after loading)."""
    waited = 0
    while True:
        for pattern in (site.applied, site.elsewhere, site.apply):
            for role in ("button", "link"):
                b = page.get_by_role(role, name=re.compile(pattern, re.I))
                if b.count():
                    first = b.first
                    text = (first.inner_text() or first.get_attribute("value")
                            or first.get_attribute("aria-label") or "").strip()
                    return text, first
        if waited >= wait_ms:
            return "", None
        page.wait_for_timeout(1000)
        waited += 1000


def _save_page(settings: Settings, candidate_id: str, pick: Pick, page) -> None:
    """Keep the question page, so a later version can answer such questions from the preferences."""
    folder = settings.runtime_dir / "logs" / "apply_questions"
    folder.mkdir(parents=True, exist_ok=True)
    name = f"{candidate_id}_{pick.site}_{datetime.now():%Y%m%d_%H%M%S}.html"
    try:
        (folder / name).write_text(page.content(), encoding="utf-8")
    except Exception:  # the page may be navigating; the job is already marked Needs input
        pass
