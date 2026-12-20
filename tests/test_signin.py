"""Signed-in state per job site: recorded by the runs, shown on the page, re-opened by a strict link."""
from jobhunter import signin


def _settings(tmp_path, monkeypatch):
    from jobhunter.config import load_settings
    s = load_settings()
    monkeypatch.setattr(type(s), "output", lambda self, cid: tmp_path / cid)
    return s


def test_record_and_load_keep_the_latest_state(tmp_path, monkeypatch):
    s = _settings(tmp_path, monkeypatch)
    assert signin.load(s, "X") == {}
    signin.record(s, "X", "naukri", signin.SIGNED_OUT, "found by the morning search")
    signin.record(s, "X", "iimjobs", signin.OK)
    signin.record(s, "X", "naukri", signin.OK)
    got = signin.load(s, "X")
    assert got["naukri"]["state"] == "ok" and got["iimjobs"]["state"] == "ok"
    assert not any(k in (tmp_path / "X" / "signin.json").read_text().lower() for k in ("password", "cookie"))


def test_only_a_login_page_counts_as_signed_out():
    assert signin.is_sign_in_wall("naukri: The site showed a sign-in or check page (https://www.naukri.com/nlogin/login)")
    assert not signin.is_sign_in_wall("iimjobs: The site showed a bot check")
    assert not signin.is_sign_in_wall("naukri: Naukri showed a CAPTCHA")


def test_login_link_is_strict(capsys, monkeypatch):
    from jobhunter import __main__ as m
    from jobhunter.config import load_settings
    s = load_settings()
    opened = []
    monkeypatch.setattr(m, "login", lambda settings, c, site: opened.append((c.id, site)))
    who = m.load_active_candidates(s)[0].id
    assert m.apply_link(s, f"mastersearch://login/{who}/gmail") == 1         # unknown site
    assert m.apply_link(s, "mastersearch://login/Nobody/naukri") == 1        # unknown person
    assert m.apply_link(s, "evil://login/" + who + "/naukri") == 1           # wrong scheme
    assert opened == []
    assert m.apply_link(s, f"mastersearch://login/{who}/naukri") == 0
    assert opened == [(who, "naukri")]


def test_page_shows_signed_out_sites_with_a_button_only_on_the_laptop(tmp_path, monkeypatch):
    from jobhunter import report
    s = _settings(tmp_path, monkeypatch)
    from jobhunter.config import load_active_candidates
    c = load_active_candidates(s)[0]
    signin.record(s, c.id, "naukri", signin.SIGNED_OUT, "found by the morning search")
    local, phone = report.build(s, c), report.build(s, c, public=True)
    assert '"signin": {"naukri": {"state": "signed out"' in local
    assert '"local": true' in local and '"local": false' in phone
