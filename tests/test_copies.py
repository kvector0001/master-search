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
