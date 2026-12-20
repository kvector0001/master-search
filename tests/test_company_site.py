"""Board jobs (We Work Remotely) linked to the same job on the employer's own site."""
import sqlite3

from jobhunter import company_site
from jobhunter.collectors import ats

AD = """Headquarters: Remote - US
URL: https://acme.example
Application Link:
https://acme.example/careers/eng-manager-42
We are hiring an engineering manager."""


def _job(desc, url="https://weworkremotely.com/remote-jobs/acme-eng-manager"):
    return ats.Job(source="weworkremotely", external_id=url, title="Engineering Manager, Payments",
                   company="Acme", company_country="", location="Remote", url=url, description=desc)


def test_reads_the_application_link_and_website_from_the_ad():
    assert company_site.from_ad(AD) == ("https://acme.example/careers/eng-manager-42", "https://acme.example")
    # A link back to the board itself is not the employer's site.
    assert company_site.from_ad("Application Link: https://weworkremotely.com/x")[0] == ""
    assert company_site.from_ad("no links here") == ("", "")


def test_same_title_ignores_order_case_and_remote():
    assert company_site.same_title("Engineering Manager, Payments", "payments engineering manager (Remote)")
    assert not company_site.same_title("Engineering Manager", "Senior Engineering Manager")


def test_fill_uses_the_ad_link_then_the_company_site_once(monkeypatch):
    db = sqlite3.connect(":memory:")
    calls = []
    monkeypatch.setattr(company_site, "find_on_site",
                        lambda web, co, site, title, careers="": calls.append(site) or "https://boards.greenhouse.io/acme/jobs/1")
    with_link = _job(AD)
    without = _job("URL: https://acme.example\nWe are hiring.", url="https://weworkremotely.com/remote-jobs/b")
    no_site = _job("We are hiring.", url="https://weworkremotely.com/remote-jobs/c")
    assert company_site.fill(None, db, [with_link, without, no_site]) == 2
    assert with_link.apply_url.endswith("eng-manager-42")
    assert without.apply_url == "https://boards.greenhouse.io/acme/jobs/1" and no_site.apply_url == ""
    assert calls == ["https://acme.example"]
    # Second run: the found link comes from the cache, the site is not read again.
    again = _job("URL: https://acme.example\nWe are hiring.", url="https://weworkremotely.com/remote-jobs/b")
    company_site.fill(None, db, [again])
    assert again.apply_url and calls == ["https://acme.example"]


def test_a_failed_lookup_leaves_the_job_and_is_retried_later(monkeypatch):
    db = sqlite3.connect(":memory:")
    def boom(*a):
        raise ats.Unsupported("no reader for this site yet")
    monkeypatch.setattr(company_site, "find_on_site", boom)
    j = _job("URL: https://acme.example")
    assert company_site.fill(None, db, [j]) == 0 and j.apply_url == ""
    assert db.execute("SELECT found FROM company_link").fetchone() == ("",)
