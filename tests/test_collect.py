import httpx
import pytest

from jobhunter import rules, score
from jobhunter.collectors import ats
from jobhunter.config import TargetCompany, load_candidate, load_settings
from jobhunter.web import Blocked, Web

PREFS = load_candidate("PR-MS", load_settings()).prefs
CO = TargetCompany(company="Acme", country="UAE")
GOOD_AD = "12+ years of experience. Java, Spring Boot, Kubernetes, payments, fintech, LLMs."


def job(title="Senior Engineering Manager", location="Whitefield, Bangalore, India",
        description=GOOD_AD, **kw):
    return ats._job("test", CO, "1", title, location, "https://x/1", description=description, **kw)


def web(handler, robots=""):
    def route(request):
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text=robots, headers={"content-type": "text/plain"})
        return handler(request)
    return Web((1, 2), httpx.Client(transport=httpx.MockTransport(route)), sleep=lambda s: None)


# ---------- web ----------

def test_block_stops_the_host_for_the_run():
    calls = []
    w = web(lambda r: calls.append(1) or httpx.Response(429))
    for _ in range(2):
        with pytest.raises(Blocked, match="429"):
            w.get("https://site.com/jobs")
    assert len(calls) == 1


def test_robots_txt_is_obeyed():
    w = web(lambda r: pytest.fail("must not be requested"), "User-agent: *\nDisallow: /")
    with pytest.raises(Blocked, match="robots"):
        w.get("https://site.com/jobs")


# ---------- collectors ----------

@pytest.mark.parametrize("url, expected", [
    ("https://job-boards.eu.greenhouse.io/tamara", ("greenhouse", ("tamara",))),
    ("https://jobs.lever.co/meesho", ("lever", (None, "meesho"))),
    ("https://target.wd5.myworkdayjobs.com/en-US/targetcareers",
     ("workday", ("target.wd5.myworkdayjobs.com", "target", "targetcareers"))),
    ("https://a.fa.em2.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX_1",
     ("oracle", ("a.fa.em2.oraclecloud.com", "CX_1"))),
])
def test_detect_from_url(url, expected):
    assert ats.detect(None, url) == expected


def test_workday_pages_and_total():
    def handler(request):
        offset = int(__import__("json").loads(request.content)["offset"])
        posts = [{"title": f"Job {i}", "externalPath": f"/job/{i}", "locationsText": "Bangalore"}
                 for i in range(offset, min(offset + 20, 25))]
        return httpx.Response(200, json={"total": 25 if offset == 0 else 0, "jobPostings": posts})
    result = ats.workday(web(handler), CO, ats.Query(10), "t.wd5.myworkdayjobs.com", "t", "s")
    assert len(result.jobs) == 25 and not result.truncated
    assert ats.workday(web(handler), CO, ats.Query(1), "t.wd5.myworkdayjobs.com", "t", "s").truncated


ROW = ('<tr class="data-row"><td><span class="jobTitle hidden-phone"><a href="/Co/job/Bengaluru-Data-Architect-KA/{id}/" '
       'class="jobTitle-link">Data &amp; AI Architect</a></span><span class="jobLocation visible-phone">'
       '<span class="jobLocation"> Bengaluru, KA, IN </span></span><span class="jobDate visible-phone">Dec 8, 2026 </span></td></tr>')
TILE = ('<li class="job-tile job-id-{id}" data-url="/job/Pune-Analyst/{id}/"><a class="jobTitle-link x" '
        'href="/job/Pune-Analyst/{id}/"> Analyst </a><a class="jobTitle-link" href="/job/Pune-Analyst/{id}/">Analyst</a>'
        '<span aria-describedby="job-{id}-desktop-section-location-value" class="section-label"> Location </span>'
        '<div id="job-{id}-desktop-section-location-value">Pune, MH, IN </div></li>')


@pytest.mark.parametrize("layout", [ROW, TILE])
def test_successfactors_pages(layout):
    seen = []
    def handler(request):
        start = int(request.url.params["startrow"])
        seen.append((request.url.path, request.url.params["locationsearch"], start))
        rows = [layout.format(id=1000000 + start + i) for i in range(10 if start < 20 else 3)]
        return httpx.Response(200, text="".join(rows) + '<span class="srHelp">Page 1 of 3</span>')
    result = ats.successfactors(web(handler), CO, ats.Query(5), "jobs.co.com")
    assert len(result.jobs) == 23 and not result.truncated
    assert seen == [("/search/", "IN", 0), ("/search/", "IN", 10), ("/search/", "IN", 20)]
    assert ats.successfactors(web(handler), CO, ats.Query(2), "jobs.co.com").truncated
    j = result.jobs[0]
    assert j.source == "successfactors" and j.url.startswith("https://jobs.co.com/") and j.url.endswith("/1000000/")
    if layout is ROW:
        assert (j.title, j.location, j.posted_at) == ("Data & AI Architect", "Bengaluru, KA, IN", "2026-12-08")
    else:
        assert (j.title, j.location) == ("Analyst", "Pune, MH, IN")


def test_successfactors_keeps_indian_jobs_only():
    rows = ROW.format(id=1000001) + ROW.format(id=1000002).replace("Bengaluru, KA, IN", "Hamburg, DE")
    result = ats.successfactors(web(lambda r: httpx.Response(200, text=rows)), CO, ats.Query(3), "jobs.co.com")
    assert [j.external_id for j in result.jobs] == ["1000001"]


def test_successfactors_detected_and_ad_read():
    page = '<html><link href="https://rmkcdn.successfactors.com/x.css"></html>'
    w = web(lambda r: httpx.Response(200, text=page))
    assert ats.detect(w, "https://jobs.co.com/") == ("successfactors", ("jobs.co.com",))
    ad = '<div><span class="jobdescription"><p>Lead <b>the</b> team</p></span>\n</div>'
    w = web(lambda r: httpx.Response(200, text=ad))
    job = ats._job("successfactors", CO, "1", "T", "Bengaluru", "https://jobs.co.com/job/T/1/")
    assert ats.ad_text(w, job) == "Lead the team"


def test_successfactors_keeps_off_the_rss_feed():
    w = web(lambda r: httpx.Response(200, text=""), "User-agent: *\nDisallow: /services/")
    assert ats.successfactors(w, CO, ats.Query(2), "jobs.co.com").jobs == []


# ---------- rules ----------

@pytest.mark.parametrize("location, remote, bucket", [
    ("Whitefield, Bangalore", False, "bengaluru near home"),
    ("Outer Ring Road, Manyata, Bengaluru", False, None),
    ("Bengaluru, India", False, "check location"),
    ("Remote, India", False, "remote"),
    ("Remote - Dubai", False, None),
    ("Remote", False, "check location"),
    ("Hyderabad, India", False, None),
    ("India", False, "check location"),
])
def test_location(location, remote, bucket):
    # The rules, with fixed area lists (each candidate's own lists change, 22 Dec 2026).
    prefs = PREFS.model_copy(deep=True)
    area = prefs.location.near_home[0]
    area.accept_areas, area.reject_areas = ["Whitefield", "Outer Ring Road"], ["Manyata", "Electronic City"]
    area.other_in_city = "flag_for_review"
    assert rules.location_bucket(job(location=location, remote=remote), prefs) == bucket


@pytest.mark.parametrize("title, fits", [
    ("Sr. Engineering Manager - Checkout", True),
    ("Director, Software Engineering", True),
    ("Engineer II", False),
])
def test_role(title, fits):
    assert bool(rules.match_role(title, PREFS)) == fits


# ---------- scoring ----------

@pytest.mark.parametrize("text, expected", [
    ("12+ years of engineering experience, 3+ years leading teams", (12, None)),
    ("Experience: 10-15 yrs", (10, 15)),
    ("We have 50 years of experience in retail", None),
    ("Founded 12 years ago", None),
])
def test_years(text, expected):
    assert score.years_asked(text) == expected


@pytest.mark.parametrize("extra, why", [
    ("", ""),
    ("\nMust be fluent in Arabic", "language: Arabic"),
    ("\nFluent English. Arabic is a plus", ""),
    ("\nA PhD is required", "dealbreaker: PhD required"),
    ("\nPhD preferred, not required", ""),
])
def test_text_rules(extra, why):
    assert score.full_check(job(description=GOOD_AD + extra), PREFS).dropped == why


def test_score_is_the_sum_of_the_points_shown():
    v = score.full_check(job(), PREFS)
    points = [int(p) for p in __import__("re").findall(r"\+(\d+)(?:;|$)", v.reason)]
    assert v.score == min(100, sum(points)) and "gulf_hq_employer" in v.matched
    weak = score.full_check(job(title="Engineering Manager", location="Bengaluru",
                                description="Run the canteen."), PREFS)
    assert weak.score < v.score


def test_too_junior_is_dropped():
    assert "asks 5+ years" in score.full_check(
        job(description="5+ years of experience"), PREFS).dropped


def test_open_ended_years_can_have_a_lower_bar():
    prefs = PREFS.model_copy(deep=True)
    prefs.seniority.min_years_required, prefs.seniority.min_years_open_ended = 11, 10
    prefs.seniority.min_years_lower_end = None
    verdict = lambda ask: score.full_check(job(description=f"{ask} years of experience"), prefs).dropped
    assert verdict("5-10") and verdict("10-10") and verdict("9+")
    assert not verdict("10+") and not verdict("8-12")


def test_strict_lower_end_for_pr():
    # 18 Dec 2026: the ad's lower end must be 12 or more.
    verdict = lambda ask: score.full_check(job(description=f"{ask} years of experience"), PREFS).dropped
    assert verdict("8-12") and verdict("10-15") and verdict("10+")
    assert not verdict("12+") and not verdict("12-18") and not verdict("15-20")


def test_core_skills_need_one_domain_and_one_craft_word():
    from jobhunter.config import CoreSkills
    prefs = PREFS.model_copy(deep=True)
    prefs.match.core_skills = CoreSkills(domain=["payments", "banking"], craft=["Java", "Kubernetes"])
    prefs.must_have.append(type(prefs.must_have[0])(id="core_skills", rule="x"))
    check = lambda text: score.full_check(job(description="12+ years of experience. " + text), prefs).dropped
    assert not check("Payments platform on Java.")
    assert "domain" in check("Java and Kubernetes at a food delivery app.")
    assert "craft" in check("Banking operations team.")
    assert not score.full_check(job(description=""), prefs).dropped  # unread ad: kept, flagged


def test_penalties_and_optional_domain():
    from jobhunter.config import CoreSkills, Penalty
    prefs = PREFS.model_copy(deep=True)
    prefs.match.core_skills = CoreSkills(craft=["Java"])  # any domain
    prefs.match.penalties = [Penalty(name="startup", text_has=["Series A"], points=-15)]
    prefs.must_have.append(type(prefs.must_have[0])(id="core_skills", rule="x"))
    base = score.full_check(job(description="12+ years of experience. Java at a food app."), prefs)
    hit = score.full_check(job(description="12+ years of experience. Java at a Series A food app."), prefs)
    assert not base.dropped and not hit.dropped
    assert hit.score == base.score - 15 and "penalty: startup -15" in hit.reason


def test_big_employer_matches_whole_words():
    assert score._big_employer(job().model_copy(update={"company": "Amazon Development Centre India"}) if hasattr(job(), "model_copy") else __import__("dataclasses").replace(job(), company="Amazon Development Centre India"), PREFS, "", "", 10) == 10
    assert score._big_employer(job().model_copy(update={"company": "Amazonia Foods"}) if hasattr(job(), "model_copy") else __import__("dataclasses").replace(job(), company="Amazonia Foods"), PREFS, "", "", 10) == 0


def test_remote_board_jobs_and_other_country_ads():
    from jobhunter.collectors import remote_boards as rb
    assert rb.limited_elsewhere("Engineering Manager | UK | Remote", "")
    assert rb.limited_elsewhere("Director", "This role is US only.")
    assert not rb.limited_elsewhere("Director", "We hire anywhere. Our US customers love us.")
    anywhere = job(location="Remote - Anywhere in the World", remote=True)
    india = job(location="Remote - India, United States", remote=True)
    usa = job(location="Remote - USA Only", remote=True)
    assert rules.location_bucket(anywhere, PREFS) == "check location"
    assert rules.location_bucket(india, PREFS) == "remote"
    assert rules.location_bucket(usa, PREFS) is None


def test_same_job_on_two_sources_is_kept_once():
    from jobhunter.__main__ import _one_per_job
    site = job(title="AVP - Technology - Data Engineer")
    board = ats._job("himalayas", CO, "9", "AVP Technology Data Engineer", "Remote - India",
                     "https://himalayas.app/x")
    other = job(title="Head of Engineering").__class__(**{**job().__dict__, "url": "https://x/2",
                                                          "title": "Head of Engineering"})
    assert _one_per_job([site, board, other]) == [site, other]


def test_second_run_same_day_updates_instead_of_replacing(tmp_path):
    import csv as _csv
    from datetime import date as _date
    from jobhunter.__main__ import _merge_with_today
    day = _date.today().isoformat()
    with (tmp_path / f"jobs_{day}.csv").open("w", newline="", encoding="utf-8-sig") as f:
        w = _csv.DictWriter(f, ["url", "score", "title"]); w.writeheader()
        w.writerows([{"url": "https://a", "score": 90, "title": "A"}, {"url": "https://b", "score": 80, "title": "B"}])
    keep, drop = _merge_with_today(tmp_path, [{"url": "https://c", "score": 70, "title": "C"}],
                                   [{"url": "https://b", "score": 0, "title": "B", "reason": "DROPPED: x"}])
    assert [r["url"] for r in keep] == ["https://a", "https://c"]  # a kept from earlier, b now dropped
    assert [r["url"] for r in drop] == ["https://b"]
