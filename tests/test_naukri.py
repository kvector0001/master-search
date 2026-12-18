"""Naukri parsing, on made-up data shaped like Naukri's page responses. Never touches naukri.com."""
from jobhunter import rules, score
from jobhunter.collectors import naukri
from jobhunter.config import load_candidate, load_settings

SEARCH = {"noOfJobs": 2, "jobDetails": [
    {"title": "Senior Engineering Manager - Payments", "jobId": "171225001",
     "companyName": "Big Bank Technology Centre", "jdURL": "/job-listings-senior-em-payments-171225001",
     "jobDescription": "Lead <b>payments</b> platform engineering on Java and Kubernetes.",
     "tagsAndSkills": "Java,Kubernetes,Payments,Microservices",
     "placeholders": [{"type": "experience", "label": "14-20 Yrs"},
                      {"type": "salary", "label": "80-110 Lacs P.A."},
                      {"type": "location", "label": "Hybrid - Bengaluru(Whitefield)"}],
     "createdDate": 1765843200000},
    {"title": "Engineering Manager", "jobId": "171225002", "companyName": "Remote Co",
     "jdURL": "https://www.naukri.com/job-listings-em-171225002?src=x",
     "placeholders": [{"type": "location", "label": "Remote"}]},
    {"title": "", "jdURL": "/job-listings-broken"},
]}
JOB = {"jobDetails": {"description": "<p>Own the payments platform.</p>", "minimumExperience": 14,
                      "maximumExperience": 20,
                      "keySkills": {"preferred": [{"label": "Java"}], "other": [{"label": "AWS"}]}}}


def test_search_urls():
    city = naukri.search_url(naukri.Search("Senior Engineering Manager", "bengaluru"), 2, 20, 3)
    assert city.startswith("https://www.naukri.com/senior-engineering-manager-jobs-in-bangalore-2?")
    assert "experience=20" in city and "jobAge=3" in city and "l=bangalore" in city
    remote = naukri.search_url(naukri.Search("Principal Engineer", None), 1, 20, 3)
    assert "/principal-engineer-jobs?" in remote and "wfhType=2" in remote


def test_parse_search():
    jobs = naukri.parse_search(SEARCH)
    assert [j.external_id for j in jobs] == ["171225001", "171225002"]  # the broken row is skipped
    a, b = jobs
    assert a.url == "https://www.naukri.com/job-listings-senior-em-payments-171225001"
    assert b.url == "https://www.naukri.com/job-listings-em-171225002" and b.remote
    assert "Experience: 14-20 Yrs" in a.description and "Lacs" in a.description
    assert score.years_asked(a.description) == (14, 20)


def test_parse_job():
    text = naukri.parse_job(JOB)
    assert text.startswith("Own the payments platform.")
    assert "14-20 years" in text and "Java" in text and "AWS" in text
    assert naukri.parse_job({}) == ""


def test_naukri_job_through_prs_rules():
    prefs = load_candidate("PR-MS", load_settings()).prefs
    a = naukri.parse_search(SEARCH)[0]
    assert rules.match_role(a.title, prefs)
    assert rules.location_bucket(a, prefs)  # an accepted Bengaluru area
    v = score.full_check(a, prefs)
    assert not v.dropped, v.dropped
