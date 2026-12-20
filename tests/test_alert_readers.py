"""Alert-email readers (made-up emails in each site's layout; real samples stay out of the repo)."""
from jobhunter.collectors import email_alerts as ea

LINKEDIN = """<p>Hi, Acme is hiring</p>
<a href="https://www.linkedin.com/comm/jobs/view/111/?trackingId=x&amp;midToken=y"><img></a>
<a href="https://www.linkedin.com/comm/jobs/view/111/?trackingId=x"><p>Head of Engineering</p></a>
<p>Acme Payments &middot; Bengaluru (Remote)</p><p>12 company alumni</p>
<a href="https://www.linkedin.com/comm/jobs/view/222/?trackingId=z">Director of Engineering</a>
<p>Beta Bank &middot; Gurugram</p>
<a href="https://www.linkedin.com/comm/jobs/search-results/">See all jobs</a>"""

IIMJOBS = """<a href="https://cm.iimjobs.com?data=%7B%22encEmail%22%3A%22secret%22%7D&amp;redirect=https%3A%2F%2Fwww.iimjobs.com%2Fj%2Facme-senior-engineering-manager-1752250%3Fref%3Dmail">
<p>Senior Engineering Manager</p><span>&#9734;</span><p>Acme &middot; 15-19 Yrs &middot; Bangalore</p></a>
<a href="https://cm.iimjobs.com?data=x&amp;redirect=https%3A%2F%2Fwww.iimjobs.com%2Fj%2Fdirector-engineering-99%3Fa%3Db">
<p>Director - Engineering</p><p>Peak Recruiters &middot; 15-20 Yrs &middot; Pune</p></a>
<a href="https://cm.iimjobs.com?data=x">unsubscribe</a>"""

INSTAHYRE = """<a href="https://click4.instahyre.com/CL0/https:%2F%2Fwww.instahyre.com%2Fjob-446205-head-of-engineering-at-acme%2F%3Fu%3Dtoken/1/abc">
<p>Head of Engineering</p><p>Acme Insurance</p><p>Mumbai</p><p>Apply here</p></a>
<a href="https://click4.instahyre.com/CL0/https:%2F%2Fwww.instahyre.com%2Fcandidate%2Fsettings%2F/1/abc">unsubscribe</a>"""


def _alert(site, html):
    return ea.Alert(site, "jobs@" + site + ".com", "alert", "2026-12-20", html, "")


def test_linkedin_title_company_place_and_clean_link():
    jobs = ea.linkedin(_alert("linkedin", LINKEDIN))
    assert [(j.title, j.company, j.location, j.remote) for j in jobs] == [
        ("Head of Engineering", "Acme Payments", "Bengaluru (Remote)", True),
        ("Director of Engineering", "Beta Bank", "Gurugram", False)]
    assert jobs[0].url == "https://www.linkedin.com/jobs/view/111/"     # no tracking query kept


def test_iimjobs_uses_the_redirect_address_without_tracking_data():
    jobs = ea.iimjobs(_alert("iimjobs", IIMJOBS))
    assert [(j.title, j.company, j.location, j.experience) for j in jobs] == [
        ("Senior Engineering Manager", "Acme", "Bangalore", "15-19 Yrs experience"),
        ("Director - Engineering", "Peak Recruiters (agency)", "Pune", "15-20 Yrs experience")]
    assert jobs[0].url == "https://www.iimjobs.com/j/acme-senior-engineering-manager-1752250"
    assert all("secret" not in j.url and "?" not in j.url for j in jobs)


def test_instahyre_title_company_city_and_no_token():
    jobs = ea.instahyre(_alert("instahyre", INSTAHYRE))
    assert [(j.title, j.company, j.location) for j in jobs] == [("Head of Engineering", "Acme Insurance", "Mumbai")]
    assert jobs[0].url == "https://www.instahyre.com/job-446205-head-of-engineering-at-acme/"


def test_every_arriving_site_now_has_a_reader_except_naukri():
    alerts = [_alert(s, "") for s in ("linkedin", "iimjobs", "instahyre", "hirist", "naukri")]
    assert ea.jobs_from_alerts(alerts)[1] == {"naukri": 1}
