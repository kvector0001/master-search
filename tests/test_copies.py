from jobhunter import copies
from jobhunter.collectors.ats import Job


def test_twin_titles():
    assert copies.twin("Senior Engineering Manager", "Engineering Manager")
    assert copies.twin("Principal Architect", "Principal Architect - Payments")
    assert not copies.twin("Principal Architect", "Principal Data Engineer")


def test_attach_copies_a_twin_from_another_source(tmp_path):
    (tmp_path / "DATA").mkdir()
    gd = Job(source="glassdoor", external_id="1", title="Engineering Manager", company="o9 Solutions",
             company_country="", location="Bengaluru", url="https://gd/1")
    pool = [("o9 Solutions Pvt Ltd", "Engineering Manager", "https://www.naukri.com/job/9", "x" * 700),
            ("Other Co", "Engineering Manager", "https://other/2", "y" * 700)]
    assert copies.attach([gd], pool, tmp_path) == 1
    assert gd.also_url == "https://www.naukri.com/job/9" and gd.also_where == "Naukri"
    assert gd.description == "x" * 700


def test_freehire_picks_same_firm_and_title():
    class R:
        def json(self):
            return {"data": [
                {"public_slug": "a", "company": "Other", "title": "Principal Architect", "description": "x" * 900},
                {"public_slug": "b", "company": "jacobs", "title": "Principal - AI Architect", "description": "y" * 900,
                 "reality": {"class": "fresh"}}]}
    class W:
        def get(self, url, **kw):
            return R()
    link, text, note = copies._freehire(W(), "Jacobs", "Principal - AI Architect")
    assert link == "https://freehire.me/jobs/b" and text == "y" * 900


def test_linkedin_jobs_get_a_copy_too(tmp_path):
    (tmp_path / "DATA").mkdir()
    li = Job(source="linkedin", external_id="1", title="Engineering Manager", company="o9 Solutions",
             company_country="", location="Bengaluru", url="https://www.linkedin.com/jobs/view/1")
    pool = [("o9 Solutions", "Engineering Manager", "https://freehire.me/jobs/em-o9", "x" * 700)]
    assert copies.attach([li], pool, tmp_path) == 1
    assert li.also_url == "https://freehire.me/jobs/em-o9" and li.description == "x" * 700


def test_freehire_source_reads_jobs():
    from jobhunter.collectors import freehire
    asked = []
    class R:
        def __init__(self, data): self.data = data
        def json(self): return self.data
    class W:
        def get(self, url, params=None, **kw):
            asked.append(params)
            if params.get("work_mode") == "remote":
                return R({"data": [{"public_slug": "r1", "title": "Principal  Architect", "company": "Acme",
                                    "location": "India", "work_mode": "remote", "description": "z" * 900},
                                   {"public_slug": "old", "title": "Architect", "company": "B",
                                    "reality": {"class": "stale"}}], "meta": {}})
            return R({"data": [{"public_slug": "b1", "title": "Engineering Manager", "company": "Acme",
                                "location": "Bengaluru, Karnataka, India", "description": "y" * 900,
                                "apply_url": "https://freehire.me/api/v1/go/b1"}], "meta": {}})
    jobs, _ = freehire.search(W(), [f"title {i}" for i in range(7)], ["Bengaluru"], days=3)
    assert len(asked) == 4                                  # 2 groups of titles x (city, remote India)
    jobs2, _ = freehire.search(W(), ["title 0"], ["Bengaluru"], companies=["Acme", "Beta Co"])
    assert asked[-1]["q"] == '"Acme" OR "Beta Co"' and asked[-1]["q_fields"] == "company"
    assert asked[0]["q"].startswith('title:"title 0" OR title:"title 1"') and asked[0]["open_within_days"] == 3
    by = {j.url: j for j in jobs}
    assert set(by) == {"https://freehire.me/jobs/b1", "https://freehire.me/jobs/r1"}
    r = by["https://freehire.me/jobs/r1"]
    assert r.remote and r.location == "Remote - India" and r.title == "Principal Architect"
    assert by["https://freehire.me/jobs/b1"].apply_url.endswith("/go/b1")
