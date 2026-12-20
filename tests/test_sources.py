"""The Sources box: one line per source from the latest run, merged so skipped sources keep their line."""
from jobhunter import sources


def _settings(tmp_path, monkeypatch):
    from jobhunter.config import load_settings
    s = load_settings()
    monkeypatch.setattr(type(s), "output", lambda self, cid: tmp_path / cid)
    return s


def test_lines_are_per_person_and_a_skipped_source_keeps_its_last_line(tmp_path, monkeypatch):
    s = _settings(tmp_path, monkeypatch)
    sources.start()
    sources.note("himalayas", sources.OK, "700 remote jobs")
    sources.note("naukri", sources.FAILED, "0 jobs; stopped: window closed", "A")
    sources.note("naukri", sources.OK, "300 jobs", "B")
    sources.save(s, "A"), sources.save(s, "B")
    assert {x["source"]: x["state"] for x in sources.for_page(s, "A")} == {"himalayas": "ok", "naukri": "failed"}
    assert {x["source"]: x["state"] for x in sources.for_page(s, "B")} == {"himalayas": "ok", "naukri": "ok"}
    # Next run without Naukri: the board line is new, Naukri's old line stays.
    sources.start()
    sources.note("himalayas", sources.FAILED, "could not read (HTTPError)")
    sources.save(s, "A")
    got = {x["source"]: x for x in sources.for_page(s, "A")}
    assert got["himalayas"]["state"] == "failed" and got["naukri"]["detail"].startswith("0 jobs")
    assert [x["source"] for x in sources.for_page(s, "A")] == ["himalayas", "naukri"]   # page order


def test_page_carries_the_sources(tmp_path, monkeypatch):
    from jobhunter import report
    from jobhunter.config import load_active_candidates
    s = _settings(tmp_path, monkeypatch)
    c = load_active_candidates(s)[0]
    sources.start()
    sources.note("naukri", sources.FAILED, "not signed in yet", c.id)
    sources.save(s, c.id)
    page = report.build(s, c, public=True)
    assert '"sources": [{"source": "naukri", "name": "Naukri", "state": "failed"' in page
