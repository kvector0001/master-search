"""The jobs iimjobs and Hirist recommend to the person ("My Jobfeed"), read in their own signed-in
Edge profile (24 Dec 2026).

The tool opens the person's own jobfeed page, as they would, and reads the job list that page itself
loads (gladiator.<site>/job/jobfeed: 50 jobs a page, each with the full ad). It scrolls once or twice
for the next pages. Nothing else is opened and nothing is sent. Every job then goes through the
person's own rules and score like any other; the apply run applies only to the ones that pass the
auto-pick bar (decision D3).

Stops a site for the run, and says so, on a sign-in page, CAPTCHA or refusal (decision D6).
LinkedIn is never read this way (D2).
"""
from __future__ import annotations

import html
import random
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from .ats import Job, says_remote

FEED = {"iimjobs": "https://www.iimjobs.com/jobfeed", "hirist": "https://www.hirist.com/jobfeed"}
HOST = {"iimjobs": "https://www.iimjobs.com", "hirist": "https://www.hirist.com"}
API = "/job/jobfeed"


@dataclass
class Outcome:
    jobs: list[Job] = field(default_factory=list)
    pages: dict[str, int] = field(default_factory=dict)      # site -> feed pages read
    stopped: dict[str, str] = field(default_factory=dict)    # site -> why it stopped
    already: dict[str, int] = field(default_factory=dict)    # site -> jobs already applied on the site


def plain(text: str) -> str:
    text = re.sub(r"<\s*(br|/p|/li|/div)\s*/?>", "\n", text or "", flags=re.I)
    text = html.unescape(re.sub(r"<[^>]+>", " ", text))
    return re.sub(r"[ \t]+", " ", re.sub(r"\n\s*\n+", "\n", text)).strip()


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def parse(site: str, data: dict) -> tuple[list[Job], int]:
    """Jobs from one jobfeed response, and how many were already applied to on the site."""
    jobs, already = [], 0
    for d in data.get("data") or []:
        if not isinstance(d, dict) or not d.get("id") or not d.get("title"):
            continue
        if d.get("applied"):
            already += 1
            continue
        company = ((d.get("companyData") or {}).get("companyName") or "").strip()
        title = " ".join(str(d.get("title")).split())
        # "Company - Head - Technology (15-20 yrs)" -> "Head - Technology"
        role = re.sub(r"\s*\(\s*\d+\s*-\s*\d+\s*yrs?\s*\)\s*$", "", title, flags=re.I)
        head, sep, rest = role.partition(" - ")
        if sep and rest and company and head.split()[0].lower() == company.split()[0].lower():
            role = rest     # "Aezion - Head of Technology" by Aezion Inc.
        role = role.strip() or " ".join(str(d.get("jobdesignation") or "").split())
        url = d.get("jobDetailUrl") or f"{HOST[site]}/j/{slug(re.sub(r'[()]', '', title))}-{d['id']}"
        places = [p.get("name", "") for p in (d.get("locations") or d.get("location") or []) if isinstance(p, dict)]
        where = ", ".join(p for p in places if p) or str(d.get("createdByAlias") or "")
        tags = [t for t in d.get("tags") or [] if isinstance(t, dict) and t.get("name")]
        parts = [plain(d.get("introText", ""))]
        if d.get("min") is not None and d.get("max") is not None:
            parts.append(f"Experience: {d['min']}-{d['max']} years.")
        if tags:
            parts.append("Skills: " + ", ".join(t["name"] + (" (mandatory)" if t.get("isMandatory") else "")
                                                for t in tags) + ".")
        if not d.get("hideSal") and d.get("maxSal"):
            parts.append(f"Salary: {d.get('minSal')}-{d.get('maxSal')} LPA.")
        posted = ""
        if isinstance(d.get("createdTime"), (int, float)):
            posted = datetime.fromtimestamp(d["createdTime"] / 1000, tz=timezone.utc).date().isoformat()
        jobs.append(Job(source=site, external_id=str(d["id"]), title=role, company=company or "Not stated",
                        company_country="", location=where, url=url.split("?")[0],
                        remote=bool(d.get("workFromHome")) or says_remote(where),
                        description="\n".join(p for p in parts if p), posted_at=posted,
                        experience=f"{d['min']}-{d['max']} yrs" if d.get("min") is not None else "",
                        apply_how="company site" if d.get("applyUrl") else "one-click"))
    return jobs, already


def _wall(page) -> str:
    url = page.url.lower().split("?")[0]
    if "login" in url or "captcha" in url:
        return "a sign-in or check page"
    try:
        if page.locator("iframe[src*='captcha'], #captcha, .g-recaptcha").count():
            return "a CAPTCHA"
        if "access denied" in (page.title() or "").lower():
            return "access denied"
    except Exception:
        return ""
    return ""


def collect(profile: Path, sites: list[str], *, pages: int = 2, delay: tuple[float, float] = (4, 9),
            sleep=time.sleep) -> Outcome:
    from playwright.sync_api import Error as PlaywrightError
    from playwright.sync_api import sync_playwright

    out = Outcome()
    seen: set[str] = set()
    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(str(profile), channel="msedge", headless=False,
                                                   no_viewport=True)
        try:
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            for n, site in enumerate(s for s in sites if s in FEED):
                if n:
                    sleep(random.uniform(*delay))
                got: list[dict] = []
                handler = lambda r: (API in r.url and r.status == 200 and got.append(r)) or None
                page.on("response", handler)
                try:
                    page.goto(FEED[site], wait_until="domcontentloaded")
                    page.wait_for_timeout(6000)
                    if why := _wall(page):
                        out.stopped[site] = why
                        continue
                    for _ in range(pages - 1):     # the next feed page loads when scrolled to the end
                        before = len(got)
                        page.mouse.wheel(0, 20000)
                        page.wait_for_timeout(int(random.uniform(*delay) * 1000))
                        if len(got) == before:
                            break
                    for r in got:
                        try:
                            jobs, already = parse(site, r.json())
                        except Exception:
                            continue
                        out.pages[site] = out.pages.get(site, 0) + 1
                        out.already[site] = out.already.get(site, 0) + already
                        for j in jobs:
                            if j.url not in seen:
                                seen.add(j.url)
                                out.jobs.append(j)
                    if not got:
                        out.stopped[site] = "the jobfeed page sent no job list (signed out or page changed?)"
                except PlaywrightError as e:
                    out.stopped[site] = (str(e).strip().splitlines() or ["error"])[0][:150]
                finally:
                    page.remove_listener("response", handler)
        finally:
            try:
                ctx.close()
            except PlaywrightError:
                pass
    return out
