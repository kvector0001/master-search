"""Naukri search in the candidate's own logged-in Edge profile (decision D3).

The tool opens Naukri's normal search pages in a visible Edge window and reads the job list the page
itself loads (its /jobapi/v3/search response). For jobs worth a closer look it opens the job page and
reads the full ad the same way (/jobapi/v4/job/). Slow on purpose: a random pause between pages,
a small number of pages and ads per run.

Stops for the run, and says so, on any block, CAPTCHA or sign-in page (decision D6): it never tries
to get past one. Naukri's robots.txt allows search and job pages for ordinary programs but blocks AI
assistants, so this runs only as the user's own program (by hand or from Task Scheduler).
"""
from __future__ import annotations

import html
import json
import random
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable
from urllib.parse import quote

from .ats import Job, says_remote

BASE = "https://www.naukri.com"
SEARCH_API = "/jobapi/v3/search"
JOB_API = "/jobapi/v4/job/"
CITY = {"bengaluru": "bangalore"}  # Naukri's own spelling in search links


class NaukriStopped(Exception):
    """A block, CAPTCHA or sign-in wall: stop Naukri for this run and report it."""


@dataclass
class Search:
    keyword: str
    city: str | None  # None = remote / work from home


@dataclass
class Outcome:
    jobs: list[Job] = field(default_factory=list)
    ad_texts: dict[str, str] = field(default_factory=dict)  # url -> full ad text read this run
    pages: int = 0
    stopped: str = ""
    errors: list[str] = field(default_factory=list)  # why a search page gave nothing
    signed_in: bool | None = None  # from the profile page at the start; None = could not tell
    recommended: int = 0           # jobs from the "Recommended jobs" page


PROFILE_PAGE = "https://www.naukri.com/mnjuser/homepage"
RECOMMENDED_PAGE = "https://www.naukri.com/mnjuser/recommendedjobs"   # "Recommended jobs" for the person


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def search_url(s: Search, page: int, years: int, job_age_days: int) -> str:
    more = f"-{page}" if page > 1 else ""
    query = f"k={quote(s.keyword)}&experience={years}&jobAge={job_age_days}"
    if s.city:
        city = CITY.get(s.city, s.city)
        return f"{BASE}/{slug(s.keyword)}-jobs-in-{city}{more}?{query}&l={city}"
    return f"{BASE}/{slug(s.keyword)}-jobs{more}?{query}&wfhType=2"


def plain(text: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", text or ""))).strip()


def apply_how(d: dict) -> str:
    """How Naukri takes applications for this job, from its search data."""
    if d.get("companyApplyJob") or d.get("applyRedirectUrl"):
        return "company site"
    return "questions" if d.get("questionnaireIdPresent") else "one-click"


def ambitionbox(d: dict) -> dict:
    """The employer's AmbitionBox rating that Naukri sends with the job (Naukri and AmbitionBox are
    both Info Edge). Tracking parameters are cut from the link."""
    a = d.get("ambitionBoxData") or {}
    if not isinstance(a, dict) or not a.get("AggregateRating"):
        return {}
    return {"rating": str(a["AggregateRating"]), "rating_count": int(a.get("ReviewsCount") or 0),
            "rating_url": str(a.get("Url") or "").split("?")[0]}


def parse_search(data: dict) -> list[Job]:
    """Jobs from one /jobapi/v3/search response. Tolerant of missing fields."""
    jobs = []
    for d in data.get("jobDetails") or []:
        title = " ".join((d.get("title") or "").split())
        url = d.get("jdURL") or ""
        if not title or not url:
            continue
        url = url if url.startswith("http") else BASE + "/" + url.lstrip("/")
        info = {p.get("type"): p.get("label", "") for p in d.get("placeholders") or [] if isinstance(p, dict)}
        where = info.get("location", "")
        # The list page only has a short summary; experience and salary lines help the rules.
        parts = [plain(d.get("jobDescription", "")),
                 f"Experience: {info['experience']}." if info.get("experience") else "",
                 f"Salary: {info['salary']}." if info.get("salary") else "",
                 f"Skills: {d['tagsAndSkills']}." if d.get("tagsAndSkills") else ""]
        jobs.append(Job(source="naukri", external_id=str(d.get("jobId") or url), title=title,
                        company=(d.get("companyName") or "").strip(), company_country="",
                        location=where, url=url.split("?")[0], remote=says_remote(where),
                        description=" ".join(p for p in parts if p),
                        posted_at=str(d.get("createdDate") or "")[:10], apply_how=apply_how(d),
                        **ambitionbox(d)))
    return jobs


def parse_job(data: dict) -> str:
    """Full ad text from one /jobapi/v4/job/<id> response."""
    d = data.get("jobDetails") or {}
    text = plain(d.get("description", ""))
    skills = d.get("keySkills") or {}
    names = [s.get("label", "") for group in skills.values() if isinstance(group, list)
             for s in group if isinstance(s, dict)] if isinstance(skills, dict) else []
    if d.get("minimumExperience") is not None and d.get("maximumExperience") is not None:
        text += f" Experience: {d['minimumExperience']}-{d['maximumExperience']} years."
    if names:
        text += " Skills: " + ", ".join(n for n in names if n) + "."
    return text.strip()


def job_lists(data, depth: int = 0) -> list[list[dict]]:
    """Lists of Naukri job records anywhere in a response (the recommended-jobs page's answer is not
    the search answer, and its shape is not known in advance): dicts with a title and a job link or id."""
    found = []
    if depth > 5:
        return found
    if isinstance(data, list):
        if data and all(isinstance(d, dict) for d in data[:3]) and isinstance(data[0], dict) \
                and data[0].get("title") and (data[0].get("jdURL") or data[0].get("jobId")):
            found.append(data)
        else:
            for x in data[:50]:
                found += job_lists(x, depth + 1)
    elif isinstance(data, dict):
        for v in data.values():
            found += job_lists(v, depth + 1)
    return found


def parse_recommended(data) -> list[Job]:
    return [j for lst in job_lists(data) for j in parse_search(
        {"jobDetails": [d if d.get("jdURL") else {**d, "jdURL": f"/job-listings-{d['jobId']}"} for d in lst]})]


def _wall(page) -> str:
    """Why the page is not usable, or '' if it is."""
    url = page.url.lower()
    if "captcha" in url or "nlogin" in url or "login" in url.split("?")[0]:
        return f"Naukri showed a sign-in or check page ({page.url.split('?')[0]})"
    try:
        if page.locator("iframe[src*='captcha'], #captcha, .g-recaptcha").count():
            return "Naukri showed a CAPTCHA"
        if "access denied" in (page.title() or "").lower():
            return "Naukri denied access"
    except Exception:  # page closing or navigating; the next step will tell
        return ""
    return ""


def collect(profile: Path, searches: list[Search], years: int, *, pages: int, job_age_days: int,
            delay: tuple[float, float], wanted: Callable[[Job], bool], known_ads: set[str],
            max_ads: int, sample_file: Path | None = None, sleep=time.sleep) -> Outcome:
    from playwright.sync_api import Error as PlaywrightError
    from playwright.sync_api import sync_playwright

    out = Outcome()
    seen: dict[str, Job] = {}
    pause = lambda: sleep(random.uniform(*delay))
    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(str(profile), channel="msedge", headless=False,
                                                   no_viewport=True)
        try:
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            # Signed in? The person's own profile page sends a signed-out visitor to the login page.
            # Searching still works signed out, so a sign-out is only noted, not a reason to stop.
            try:
                page.goto(PROFILE_PAGE, wait_until="domcontentloaded")
                page.wait_for_timeout(3000)
                why = _wall(page)
                if why and "login" not in why.lower():
                    raise NaukriStopped(why)   # a CAPTCHA or block: stop (D6)
                out.signed_in = not why
            except PlaywrightError:
                pass
            for s in searches:
                for n in range(1, pages + 1):
                    if out.pages:
                        pause()
                    try:
                        with page.expect_response(lambda r: SEARCH_API in r.url, timeout=30000) as hit:
                            page.goto(search_url(s, n, years, job_age_days), wait_until="domcontentloaded")
                        resp = hit.value
                    except PlaywrightError as e:
                        if why := _wall(page):
                            raise NaukriStopped(why)
                        msg = (str(e).strip().splitlines() or ["unknown error"])[0][:200]
                        if "closed" in msg.lower():
                            raise NaukriStopped("the Naukri Edge window was closed during the run "
                                                "(leave it open; it closes itself when done)")
                        out.errors.append(msg)
                        break  # no results call on this page: try the next search
                    out.pages += 1
                    if resp.status in (401, 403, 429, 503):
                        raise NaukriStopped(f"Naukri refused the search (HTTP {resp.status})")
                    if why := _wall(page):
                        raise NaukriStopped(why)
                    data = resp.json()
                    if sample_file and out.pages == 1:
                        sample_file.parent.mkdir(parents=True, exist_ok=True)
                        sample_file.write_text(json.dumps(data, ensure_ascii=False, indent=1)[:200000],
                                               encoding="utf-8")
                    found = parse_search(data)
                    new = [j for j in found if j.url not in seen]
                    seen.update((j.url, j) for j in new)
                    if len(found) < 20 or not new:
                        break  # last page of results
            # The jobs Naukri recommends to this person (24 Dec 2026): read like a search page.
            if out.signed_in:
                pause()
                got = []
                grab = lambda r: (r.status == 200 and "naukri.com" in r.url and "json" in
                                  (r.headers.get("content-type") or "") and got.append(r)) or None
                page.on("response", grab)
                try:
                    page.goto(RECOMMENDED_PAGE, wait_until="domcontentloaded")
                    page.wait_for_timeout(8000)
                    if why := _wall(page):
                        raise NaukriStopped(why)
                    shapes = []
                    for r in got:
                        try:
                            data = r.json()
                        except Exception:
                            continue
                        found = parse_recommended(data)
                        shapes.append({"url": r.url.split("?")[0], "jobs": len(found),
                                       "keys": list(data)[:15] if isinstance(data, dict) else type(data).__name__})
                        new = [j for j in found if j.url not in seen]
                        seen.update((j.url, j) for j in new)
                        out.recommended += len(new)
                    if sample_file:
                        sample_file.with_name(sample_file.stem + "_recommended.json").write_text(
                            json.dumps(shapes, indent=1)[:100000], encoding="utf-8")
                except PlaywrightError as e:
                    out.errors.append("recommended jobs: " + (str(e).strip().splitlines() or ["error"])[0][:150])
                finally:
                    page.remove_listener("response", grab)
            if not out.pages and out.errors:
                raise NaukriStopped(f"no search came back with results ({len(out.errors)} tried); "
                                    f"Naukri may have changed its pages. First error: {out.errors[0]}")
            # Full ads, only for jobs that already pass title + place, and only once ever.
            todo = [j for j in seen.values() if wanted(j) and j.url not in known_ads][:max_ads]
            for j in todo:
                pause()
                try:
                    with page.expect_response(lambda r: JOB_API in r.url, timeout=30000) as hit:
                        page.goto(j.url, wait_until="domcontentloaded")
                    resp = hit.value
                except PlaywrightError:
                    if why := _wall(page):
                        raise NaukriStopped(why)
                    continue
                if resp.status in (401, 403, 429, 503):
                    raise NaukriStopped(f"Naukri refused a job page (HTTP {resp.status})")
                text = parse_job(resp.json())
                if text:
                    out.ad_texts[j.url] = text
        except NaukriStopped as e:
            out.stopped = str(e)
        finally:
            out.jobs = list(seen.values())
            try:
                ctx.close()
            except PlaywrightError:
                pass
    return out
