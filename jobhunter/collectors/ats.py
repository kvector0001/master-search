"""Read open jobs from company career portals through the hiring system (ATS) behind them.

detect() turns a careers URL into (system, details); one fetch function per system turns its
feed into Jobs. Large portals are narrowed to India, the only country the tool searches.
"""
from __future__ import annotations

import html
import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Callable, Iterable
from urllib.parse import urlsplit

from ..config import TargetCompany
from ..web import Web

COUNTRY, COUNTRY_CODE, COUNTRY_SHORT = "India", "IND", "IN"


class Unsupported(Exception):
    """We can open the site but have no reader for it yet."""


@dataclass
class Job:
    source: str
    external_id: str
    title: str
    company: str
    company_country: str
    location: str
    url: str
    remote: bool = False
    description: str = ""  # blank when the feed needs one extra request per job
    posted_at: str = ""    # YYYY-MM-DD
    experience: str = ""   # years asked, when the ad is not read but a listing states them
    apply_how: str = ""    # Naukri: "one-click", "questions" or "company site"
    rating: str = ""       # employer rating from a review site the source names, e.g. "4.2"
    rating_count: int = 0
    rating_url: str = ""
    apply_url: str = ""     # board jobs: the same job on the employer's own site (company_site.py)
    company_site: str = ""  # board jobs: the employer's website, as the ad names it
    also_url: str = ""      # Glassdoor/Indeed jobs: the same job somewhere readable (copies.py)
    also_where: str = ""


@dataclass
class Query:
    """What the caller needs, so readers can skip work. Readers may return more than asked."""
    max_pages: int
    cities: list[str] = field(default_factory=list)
    wanted_title: Callable[[str], bool] = lambda title: True


@dataclass
class Result:
    jobs: list[Job]
    truncated: bool = False  # stopped at max_pages with jobs left unread


# ---------- detection ----------

PATTERNS = [
    ("greenhouse", r"(?:boards|job-boards)(?:\.eu)?\.greenhouse\.io/(?:embed/job_board/?\?for=)?([\w-]+)"),
    ("lever", r"jobs\.(eu\.)?lever\.co/([\w.-]+)"),
    ("ashby", r"jobs\.ashbyhq\.com/([\w.%-]+)"),
    ("smartrecruiters", r"(?:careers|jobs)\.smartrecruiters\.com/([\w-]+)"),
    ("workday", r"(([\w-]+)\.wd\d+\.myworkdayjobs\.com)/(?:[a-z]{2}-[A-Z]{2}/)?([\w-]+)"),
    ("oracle", r"([\w.-]+\.oraclecloud\.com)/hcmUI/CandidateExperience/\w+/sites/([\w-]+)"),
    ("amazon", r"(www\.amazon\.jobs)"),
]


def _match(text: str):
    for name, pattern in PATTERNS:
        if m := re.search(r"https?://" + pattern, text):
            return name, m.groups()
    return None


def detect(web: Web, url: str) -> tuple[str, tuple]:
    if found := _match(url):
        return found
    page = web.get(url)
    if found := _match(str(page.url)) or _match(html.unescape(page.text)):
        return found
    host = page.url.host
    if "phenompeople.com" in page.text:
        return "phenom", (host,)
    if "digitalrecruiters.com" in page.text:
        return "digitalrecruiters", (host,)
    if SF_MARK.search(page.text):
        return "successfactors", (host,)
    raise Unsupported("no reader for this site yet")


# ---------- helpers ----------

def plain(text: str | None) -> str:
    text = re.sub(r"(?i)<br\s*/?>|</(?:p|li|div|h\d)>", "\n", html.unescape(text or ""))
    text = html.unescape(re.sub(r"<[^>]+>", " ", text))
    return re.sub(r"\s*\n\s*", "\n", re.sub(r"[^\S\n]+", " ", text)).strip()


def _day(value) -> str:
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value / 1000, timezone.utc).date().isoformat()
    return str(value or "")[:10]


def says_remote(*texts: str | None) -> bool:
    return any(re.search(r"\b(remote|work from home|wfh|virtual)\b", t or "", re.I) for t in texts)


def _paged(fetch_page: Callable[[int], tuple[list, int]], max_pages: int) -> tuple[list, bool]:
    """fetch_page(offset) -> (items, total)."""
    items: list = []
    for _ in range(max_pages):
        page, total = fetch_page(len(items))
        items += page
        if not page or len(items) >= total:
            return items, False
    return items, True


# ---------- one reader per system ----------

def greenhouse(web, co, q, board):
    data = web.get(f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs?content=true").json()
    return Result([_job("greenhouse", co, j["id"], j["title"], j["location"]["name"],
                        j["absolute_url"], description=plain(j.get("content")),
                        posted_at=_day(j.get("first_published"))) for j in data["jobs"]])


def lever(web, co, q, eu, board):
    data = web.get(f"https://api.{eu or ''}lever.co/v0/postings/{board}?mode=json").json()
    jobs = []
    for j in data:
        cat = j.get("categories", {})
        place = "; ".join(cat.get("allLocations") or [cat.get("location") or ""])
        body = "\n".join([j.get("descriptionPlain", ""),
                          *(f"{s['text']}\n{plain(s['content'])}" for s in j.get("lists", [])),
                          j.get("additionalPlain", "")])
        jobs.append(_job("lever", co, j["id"], j["text"], place, j["hostedUrl"],
                         remote=j.get("workplaceType") == "remote", description=body.strip(),
                         posted_at=_day(j.get("createdAt"))))
    return Result(jobs)


def ashby(web, co, q, board):
    data = web.get(f"https://api.ashbyhq.com/posting-api/job-board/{board}").json()
    return Result([_job("ashby", co, j["id"], j["title"], j.get("location") or "", j["jobUrl"],
                        remote=bool(j.get("isRemote")), description=j.get("descriptionPlain", ""),
                        posted_at=_day(j.get("publishedAt"))) for j in data["jobs"]])


def smartrecruiters(web, co, q, board):
    def page(offset):
        d = web.get(f"https://api.smartrecruiters.com/v1/companies/{board}/postings",
                    params={"limit": 100, "offset": offset}).json()
        return d["content"], d["totalFound"]
    items, cut = _paged(page, q.max_pages)
    jobs = []
    for j in items:
        loc = j.get("location", {})
        country = {"in": COUNTRY}.get(loc.get("country", ""), loc.get("country", "").upper())
        jobs.append(_job("smartrecruiters", co, j["id"], j["name"],
                         ", ".join(filter(None, [loc.get("city"), loc.get("region"), country])),
                         f"https://jobs.smartrecruiters.com/{board}/{j['id']}",
                         remote=bool(loc.get("remote")), posted_at=_day(j.get("releasedDate"))))
    return Result(jobs, cut)


def workday(web, co, q, host, tenant, site):
    totals = []  # Workday gives the real total on the first page only

    def page(offset):
        d = web.post(f"https://{host}/wday/cxs/{tenant}/{site}/jobs",
                     json={"appliedFacets": {}, "limit": 20, "offset": offset,
                           "searchText": COUNTRY}).json()
        totals.append(d.get("total", 0))
        return d["jobPostings"], totals[0]
    items, cut = _paged(page, q.max_pages)
    return Result([_job("workday", co, j["externalPath"], j["title"], j.get("locationsText", ""),
                        f"https://{host}/{site}{j['externalPath']}",
                        remote=says_remote(j.get("remoteType")))
                   for j in items if j.get("title")], cut)


def oracle(web, co, q, host, site):
    def page(offset):
        finder = (f"findReqs;siteNumber={site},limit=100,offset={offset},"
                  "sortBy=POSTING_DATES_DESC")
        d = web.get(f"https://{host}/hcmRestApi/resources/latest/recruitingCEJobRequisitions"
                    f"?onlyData=true&expand=requisitionList.secondaryLocations&finder={finder}"
                    ).json()["items"][0]
        return d["requisitionList"], d["TotalJobsCount"]
    items, cut = _paged(page, q.max_pages)
    jobs = []
    for j in items:
        places = [j["PrimaryLocation"], *(s.get("Name") for s in j.get("secondaryLocations") or [])]
        jobs.append(_job("oracle", co, j["Id"], j["Title"], "; ".join(filter(None, places)),
                         f"https://{host}/hcmUI/CandidateExperience/en/sites/{site}/job/{j['Id']}",
                         remote=says_remote(j.get("WorkplaceType")),
                         posted_at=_day(j.get("PostedDate"))))
    return Result(jobs, cut)


def phenom(web, co, q, host):
    def page(offset):
        d = web.post(f"https://{host}/widgets", json={
            "lang": "en_in", "deviceType": "desktop", "country": "in",
            "pageName": "search-results", "pageId": "page20", "siteType": "external",
            "ddoKey": "refineSearch", "jdsource": "facets", "keywords": "", "global": True,
            "from": offset, "size": 50, "jobs": True, "counts": False,
            "all_fields": ["country"], "selected_fields": {"country": [COUNTRY]},
        }).json()["refineSearch"]
        return d["data"]["jobs"], d["totalHits"]
    items, cut = _paged(page, q.max_pages)
    return Result([_job("phenom", co, j["jobId"], j["title"],
                        j.get("address") or j.get("cityStateCountry") or j.get("location", ""),
                        f"https://{host}/in/en/job/{j['jobSeqNo']}",
                        posted_at=_day(j.get("postedDate"))) for j in items], cut)


def amazon(web, co, q, host):
    jobs, cut = [], False
    for city in q.cities:
        def page(offset):
            d = web.get(f"https://{host}/en/search.json", params={
                "normalized_country_code[]": COUNTRY_CODE, "normalized_city_name[]": city,
                "sort": "recent", "result_limit": 100, "offset": offset}).json()
            return d["jobs"], d["hits"]
        items, more = _paged(page, q.max_pages)
        cut |= more
        for j in items:
            try:
                posted = datetime.strptime(j["posted_date"], "%B %d, %Y").date().isoformat()
            except (KeyError, TypeError, ValueError):
                posted = ""
            place = f"{j.get('city') or ''}, {COUNTRY}".lstrip(", ")
            jobs.append(_job("amazon", co, j["id_icims"], j["title"], place,
                             f"https://{host}{j['job_path']}", remote=says_remote(place),
                             description=plain("\n".join(j.get(k) or "" for k in (
                                 "description", "basic_qualifications", "preferred_qualifications"))),
                             posted_at=posted))
    return Result(jobs, cut)


def digitalrecruiters(web, co, q, host):
    """The sitemap lists every job; only pages whose address fits a wanted title are opened."""
    links = re.findall(r"<loc>([^<]+/annonce/(\d+)-([^<]+))</loc>",
                       web.get(f"https://{host}/sitemap.xml").text)
    wanted = {job_id: url for url, job_id, slug in links if q.wanted_title(slug.replace("-", " "))}
    jobs = []
    for job_id, url in list(wanted.items())[:q.max_pages]:
        ad = _job_posting(web.get(url).text)
        if not ad:
            continue
        places = ad.get("jobLocation") or []
        places = places if isinstance(places, list) else [places]
        address = [p.get("address", {}) for p in places if isinstance(p, dict)]
        place = "; ".join(", ".join(str(a[k]) for k in ("streetAddress", "addressLocality",
                          "addressRegion", "addressCountry") if a.get(k))
                          for a in address if isinstance(a, dict))
        jobs.append(_job("digitalrecruiters", co, job_id, plain(ad["title"]), place, url,
                         remote=ad.get("jobLocationType") == "TELECOMMUTE",
                         description=plain(ad.get("description")),
                         posted_at=_day(ad.get("datePosted"))))
    return Result(jobs, len(wanted) > q.max_pages)


SF_MARK = re.compile(r"rmkcdn\.successfactors|jobs2web", re.I)   # SAP SuccessFactors career site builder


def _sf_field(chunk: str, *names: str) -> str:
    for name in names:
        if m := re.search(rf'(?:class="{name}(?: [^"]*)?"|id="[^"]*{name}-value")[^>]*>\s*(?:<span class="{name}">)?\s*([^<]+)', chunk):
            return " ".join(html.unescape(m[1]).split())
    return ""


def successfactors(web, co, q, host):
    """SAP SuccessFactors career sites (ExxonMobil, Adidas, SKF, Kennametal, GMR, Narayana...; 1 Jan 2027).
    Their robots.txt keeps scripts off /services/ (the RSS feed), so the public search page is read,
    narrowed to India ("IN", as the sites write it); page size differs by site (10, 15 or 25 rows)
    and both page layouts (table rows and tiles) are understood."""
    seen: dict[str, Job] = {}
    start = 0
    for page in range(q.max_pages):
        text = web.get(f"https://{host}/search/",
                       params={"q": "", "locationsearch": COUNTRY_SHORT, "startrow": start}).text
        chunks = re.split(r'class="(?:data-row|job-tile)[ "]', text)[1:]
        new = 0
        for chunk in chunks:
            tag = re.search(r'(?s)<a\b([^>]*jobTitle-link[^>]*)>(.*?)</a>', chunk)
            href = tag and re.search(r'href="([^"]+)"', tag[1])
            jid = href and re.search(r"/(\d{5,})/?$", href[1])
            if not jid or jid[1] in seen:
                continue
            new += 1
            place = _sf_field(chunk, "jobLocation", "section-location")
            seen[jid[1]] = None
            if place and not re.search(r"\bIN\b|India", place):
                continue            # the site's search is loose: keep Indian jobs only
            posted = _sf_field(chunk, "jobDate", "section-date")
            try:
                posted = datetime.strptime(posted, "%b %d, %Y").date().isoformat()
            except ValueError:
                posted = ""
            seen[jid[1]] = _job("successfactors", co, jid[1], plain(tag[2]), place,
                                f"https://{host}{html.unescape(href[1])}", posted_at=posted)
        start += len(chunks)
        last = re.search(r"Page \d+ of (\d+)", text)
        if not new or (last and page + 1 >= int(last[1])):
            return Result([j for j in seen.values() if j], False)
    return Result([j for j in seen.values() if j], True)


def _job_posting(page: str) -> dict | None:
    for block in re.findall(r"(?s)<script[^>]*ld\+json[^>]*>(.*?)</script>", page):
        try:
            data = json.loads(block, strict=False)
        except json.JSONDecodeError:
            continue
        for item in data if isinstance(data, list) else [data]:
            if isinstance(item, dict) and item.get("@type") == "JobPosting":
                return item
    return None


def _job(source, co: TargetCompany, external_id, title, location, url, remote=False, **kw) -> Job:
    return Job(source=source, external_id=str(external_id), title=" ".join(title.split()),
               company=co.company, company_country=co.country, location=" ".join(location.split()),
               url=url, remote=remote or says_remote(title, location), **kw)


READERS = {f.__name__: f for f in (greenhouse, lever, ashby, smartrecruiters, workday, oracle,
                                   phenom, amazon, digitalrecruiters, successfactors)}


def collect(web: Web, company: TargetCompany, query: Query) -> Result:
    if not company.careers_url:
        raise Unsupported("careers page not known; add careers_url to the company list")
    system, details = detect(web, company.careers_url)
    return READERS[system](web, company, query, *details)


def ad_text(web: Web, job: Job) -> str:
    """The full ad, for systems whose feed lists jobs without it."""
    parts = urlsplit(job.url)
    base = f"https://{parts.netloc}"
    if job.source == "oracle":
        site = parts.path.split("/sites/")[1].split("/")[0]
        items = web.get(f"{base}/hcmRestApi/resources/latest/recruitingCEJobRequisitionDetails"
                        f"?expand=all&onlyData=true&finder=ById;Id=%22{job.external_id}%22,"
                        f"siteNumber={site}").json()["items"]
        return "\n".join(plain(items[0].get(k)) for k in (
            "ExternalDescriptionStr", "ExternalResponsibilitiesStr",
            "ExternalQualificationsStr")).strip() if items else ""
    if job.source == "smartrecruiters":
        board = parts.path.split("/")[1]
        ad = web.get(f"https://api.smartrecruiters.com/v1/companies/{board}/postings/"
                     f"{job.external_id}").json()["jobAd"]["sections"]
        return "\n".join(plain(s.get("text")) for k, s in ad.items()
                         if k != "companyDescription" and isinstance(s, dict)).strip()
    if job.source == "workday":
        _, (host, tenant, site) = _match(job.url)
        info = web.get(f"https://{host}/wday/cxs/{tenant}/{site}{job.external_id}").json()
        return plain(info["jobPostingInfo"]["jobDescription"])
    if job.source in ("iimjobs", "hirist"):
        # Their job pages fill the ad in the browser from this public job-details address.
        host = "gladiator.iimjobs.com" if job.source == "iimjobs" else "gladiator.hirist.tech"
        jid = re.search(r"-(\d+)/?$", parts.path)
        if not jid:
            return ""
        data = web.get(f"https://{host}/job/detail?jobcode={jid[1]}",
                       headers={"accept": "application/json"}).json().get("data") or {}
        return plain(data.get("introText"))
    if job.source == "successfactors":
        page = web.get(job.url).text
        if m := re.search(r'(?s)<span class="jobdescription">(.*?)</span>\s*</div>', page):
            return plain(m[1])
        return plain((_job_posting(page) or {}).get("description"))
    if job.source == "phenom":
        return plain((_job_posting(web.get(job.url).text) or {}).get("description"))
    return ""


def dedupe(jobs: Iterable[Job]) -> list[Job]:
    """One entry per link, and per company + title + location (the same ad posted twice)."""
    seen, out = set(), []
    for j in jobs:
        keys = {j.url, (j.company.casefold(), j.title.casefold(), j.location.casefold())}
        if not keys & seen:
            out.append(j)
        seen |= keys
    return out
