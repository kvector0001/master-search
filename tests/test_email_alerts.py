"""Turning job-alert emails into jobs (collectors/email_alerts.py). Made-up emails, same layout."""
from jobhunter import score
from jobhunter.collectors import email_alerts as e

from test_collect import PREFS


def card(title, meta, target):
    tracked = ("https://postoffice.hirist.com/CL0/" + target.replace("/", "%2F").replace("?", "%3F")
               .replace("=", "%3D").replace("&", "%26") + "/1/0101-abc/xyz=452")
    return (f'<a href="{tracked}" style="x"><p class="job-title-cell" style="y">{title}</p>'
            f'<p class="meta-cell" style="z">{meta}</p></a>')


HIRIST = e.Alert("hirist", "info@hirist.com", "10+ Top Tech Jobs Curated for You", "2026-12-17",
                 card("Engineering Director", "BrandMyHR &nbsp;·&nbsp; 13-22 Yrs &nbsp;·&nbsp; Bangalore/Gurgaon",
                      "https://www.hirist.com/j/acme-engineering-director-1687304?ref=ep_ml&jsAuth=SECRET")
                 + card("Advanced Programme in CSR", "IIM Indore &nbsp;·&nbsp; 6 Months",
                        "https://www.hirist.com/course/IIM-Indore-CSR")
                 + card("Senior Engineering Manager", "Acme Bank &nbsp;·&nbsp; 5-10 Yrs &nbsp;·&nbsp; Bangalore",
                        "https://www.hirist.com/j/acme-sem-1690001?ref=x"), "")


def test_hirist_jobs_without_courses_or_tokens():
    jobs = e.hirist(HIRIST)
    assert [j.title for j in jobs] == ["Engineering Director", "Senior Engineering Manager"]
    first = jobs[0]
    assert first.url == "https://www.hirist.com/j/acme-engineering-director-1687304"
    assert "SECRET" not in repr(jobs) and "postoffice" not in first.url
    assert first.company == "BrandMyHR (agency)" and first.location == "Bangalore/Gurgaon"
    assert first.external_id == "1687304" and first.source == "hirist" and first.description == ""


def test_years_in_the_listing_are_checked_without_the_ad():
    director, too_junior = e.hirist(HIRIST)
    assert not score.full_check(director, PREFS).dropped
    assert "asks 5-10 years" in score.full_check(too_junior, PREFS).dropped


def test_sites_without_a_reader_are_counted():
    other = e.Alert("linkedin", "jobs@linkedin.com", "New jobs", "", "<p>x</p>", "")
    jobs, waiting = e.jobs_from_alerts([HIRIST, other])
    assert len(jobs) == 2 and waiting == {"linkedin": 1}
