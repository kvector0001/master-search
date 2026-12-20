"""Employers to watch: board jobs with the person's titles count for their employer."""
from datetime import date

from jobhunter import employers
from jobhunter.collectors import ats


def _settings(tmp_path, monkeypatch):
    from jobhunter.config import load_settings
    s = load_settings()
    monkeypatch.setattr(type(s), "output", lambda self, cid: tmp_path / cid)
    return s


def test_counts_matching_titles_and_finds_careers_once(tmp_path, monkeypatch):
    from jobhunter.config import load_active_candidates
    s = _settings(tmp_path, monkeypatch)
    c = next(x for x in load_active_candidates(s) if x.id == "PR-MS")
    title = next(t for role in c.prefs.roles.values() for t in role.titles)
    jobs = [ats.Job(source="himalayas", external_id=u, title=title, company="Acme Job Board", company_country="",
                    location="Remote - Worldwide", url=u, description="URL: https://acme.example")
            for u in ("https://x/1", "https://x/2")]
    jobs.append(ats.Job(source="himalayas", external_id="https://x/3", title="Barista", company="Cafe",
                        company_country="", location="Remote", url="https://x/3"))
    looked = []
    monkeypatch.setattr(employers.company_site, "careers_page", lambda web, site: looked.append(site) or "https://boards.greenhouse.io/acme")
    assert employers.update(s, None, c, jobs, {}, today=date(2026, 12, 20)) == 1
    rows = employers.for_page(s, c.id)
    assert [(r["company"], r["jobs"], r["readable"]) for r in rows] == [("Acme Job Board", 2, "greenhouse")]
    employers.update(s, None, c, jobs, {}, today=date(2026, 12, 21))
    assert looked == ["https://acme.example"]          # careers page looked up once
    employers.update(s, None, c, [], {}, today=date(2027, 3, 1))
    assert employers.for_page(s, c.id) == []           # not seen for 45+ days: dropped
