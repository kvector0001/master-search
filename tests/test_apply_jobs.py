"""Apply runner for Naukri, iimjobs and Hirist: which jobs, how many, what each page means (apply_jobs.py)."""
import json
import os

from jobhunter import apply_jobs as a
from jobhunter.collectors import naukri

N = "https://www.naukri.com/job-listings-engineering-manager-acme-{}"
H = "https://www.hirist.com/j/acme-engineering-director-{}"
ALL = ["naukri", "iimjobs", "hirist"]


def test_apply_list_is_the_newest_file_and_keeps_only_known_sites(tmp_path):
    old = tmp_path / "apply_list_PR-MS_202612170900.json"
    new = tmp_path / "apply_list_PR-MS_202612171000.json"
    old.write_text(json.dumps({"candidate": "PR-MS", "jobs": [{"url": N.format(1)}]}))
    new.write_text(json.dumps({"candidate": "PR-MS", "jobs": [
        {"url": N.format(2), "title": "EM"}, {"url": H.format(3)},
        {"url": "https://www.iimjobs.com/j/vp-engineering-4"}, {"url": "https://evil.example/x"}]}))
    os.utime(old, (1, 1))
    path, picks, vetoed = a.apply_list("PR-MS", tmp_path)
    assert path == new and [(p.site, p.url) for p in picks] == [
        ("naukri", N.format(2)), ("hirist", H.format(3)), ("iimjobs", "https://www.iimjobs.com/j/vp-engineering-4")]
    assert a.apply_list("Vector-MS", tmp_path) == (None, [], set())


def test_cap_is_per_site_and_never_twice():
    picks = [a.Pick(N.format(i), "naukri") for i in range(20)] + [a.Pick(H.format(i), "hirist") for i in range(3)]
    log = [{"url": N.format(0), "site": "naukri", "status": a.APPLIED, "on": "2026-12-18"},
           {"url": N.format(1), "site": "naukri", "status": a.NEEDS_INPUT, "on": "2026-12-17"},
           {"url": N.format(2), "site": "", "status": a.APPLIED, "on": "2026-12-18"}]   # old rows: Naukri
    todo = a.to_do(picks, log, cap=15, today="2026-12-18", sites=ALL)
    assert sum(p.site == "naukri" for p in todo) == 13 and sum(p.site == "hirist" for p in todo) == 3
    assert {N.format(i) for i in (0, 1, 2)}.isdisjoint(p.url for p in todo)
    assert all(p.site == "hirist" for p in a.to_do(picks, log, cap=2, today="2026-12-18", sites=ALL))
    assert a.to_do(picks, log, cap=15, today="2026-12-18", sites=["naukri"])[0].site == "naukri"


def test_page_outcomes():
    assert a.outcome("naukri", "Applied") == (a.APPLIED, "already applied on Naukri")
    assert a.outcome("naukri", "Apply on company site")[0] == a.NEEDS_INPUT
    assert a.outcome("iimjobs", "Apply Now") == (a.WOULD_APPLY, "")
    assert a.outcome("hirist", "Apply", "Applied successfully") == (a.APPLIED, "")
    assert "questions" in a.outcome("naukri", "Apply", "Please answer the recruiter's questions")[1]
    assert a.outcome("hirist", "Apply", "Something else")[0] == a.NEEDS_INPUT
    assert a.outcome("iimjobs", "")[0] == a.NEEDS_INPUT


def test_how_naukri_takes_the_application():
    assert naukri.apply_how({"companyApplyJob": True}) == "company site"
    assert naukri.apply_how({"questionnaireIdPresent": True}) == "questions"
    assert naukri.apply_how({}) == "one-click"


def test_auto_picks_only_when_on_and_not_vetoed(tmp_path, monkeypatch):
    import csv as _csv
    from jobhunter.config import load_settings
    s = load_settings()
    monkeypatch.setattr(type(s), "output", lambda self, cid: tmp_path)
    with (tmp_path / "jobs_2026-12-18.csv").open("w", newline="", encoding="utf-8-sig") as f:
        w = _csv.DictWriter(f, ["url", "title", "company", "auto_pick"])
        w.writeheader()
        w.writerows([{"url": N.format(1), "auto_pick": "on"}, {"url": N.format(2), "auto_pick": "trial"},
                     {"url": N.format(3), "auto_pick": "on"}, {"url": N.format(4), "auto_pick": ""}])
    picks = a.auto_picks(s, "PR-MS", "2026-12-18", vetoed={N.format(3)})
    assert [p.url for p in picks] == [N.format(1)]


def test_auto_pick_rules():
    from jobhunter import score
    from test_collect import PREFS, job
    prefs = PREFS.model_copy(deep=True)
    prefs.apply.auto_pick.min_score, prefs.apply.auto_pick.min_cv_match = 60, 50   # the rules, not his values
    good = job(title="Engineering Manager")
    good.source, good.apply_how = "naukri", "one-click"
    v = score.Verdict(score=70, top_title=True, cv_share=0.8)
    assert score.auto_pick_ok(good, v, prefs) == ""
    assert score.auto_pick_ok(good, score.Verdict(score=59, top_title=True, cv_share=0.8), prefs) == "score under 60"
    assert score.auto_pick_ok(good, score.Verdict(score=70, top_title=False, cv_share=0.8), prefs) == "not a top title"
    assert score.auto_pick_ok(good, score.Verdict(score=70, top_title=True, cv_share=0.8, penalties=["x"]), prefs) == "has minus points"
    assert score.auto_pick_ok(good, score.Verdict(score=70, top_title=True, cv_share=0.4), prefs) == "CV match under 50%"
    good.apply_how = "questions"
    prefs.apply.answer_questions = "off"
    assert score.auto_pick_ok(good, v, prefs).startswith("recruiter questions")
    prefs.apply.answer_questions = "on"
    assert score.auto_pick_ok(good, v, prefs) == ""
    good.apply_how = "company site"
    assert score.auto_pick_ok(good, v, prefs) == "applies on the company's site"


def test_apply_link_accepts_only_an_active_candidate(capsys):
    from jobhunter.__main__ import apply_link
    from jobhunter.config import load_settings
    s = load_settings()
    for bad in ("mastersearch://apply/Nobody", "mastersearch://evil/PR-MS", "https://apply/PR-MS",
                'mastersearch://apply/x"&calc&"', "mastersearch://apply/PR-MS%20%26%20calc"):
        assert apply_link(s, bad) == 1
    assert capsys.readouterr().out.count("nothing done") == 5


def test_already_applied_rows_do_not_use_the_cap():
    picks = [a.Pick(N.format(i), "naukri") for i in range(5)]
    log = [{"url": N.format(0), "site": "naukri", "status": a.APPLIED, "on": "2026-12-18",
            "detail": "already applied on Naukri"}]
    assert len(a.to_do(picks, log, cap=2, today="2026-12-18", sites=["naukri"])) == 2


def test_stop_marker_blocks_the_rest_of_the_day(tmp_path, monkeypatch):
    from types import SimpleNamespace
    settings = SimpleNamespace(output=lambda cid: tmp_path / cid)
    m = a.stop_marker(settings, "X", "2026-12-18")
    assert m.parent == tmp_path / "X" and m.name == "apply_stopped_2026-12-18.txt"


def test_apply_list_needs_the_page_key(tmp_path):
    import json
    good = {"candidate": "X", "key": "k1", "jobs": [{"url": N.format(1)}], "skip": []}
    (tmp_path / "apply_list_X_1.json").write_text(json.dumps(good), encoding="utf-8")
    assert len(a.apply_list("X", tmp_path, key="k1")[1]) == 1
    assert a.apply_list("X", tmp_path, key="other")[1] == []


def test_auto_pick_place_without_area():
    """22 Dec 2026: 'Bengaluru' with no area passes when a known office is within commute range,
    or when the candidate allows the city with no area; never 'Bengaluru / Pune'."""
    from jobhunter import score
    from test_collect import PREFS, job
    prefs = PREFS.model_copy(deep=True)
    prefs.apply.auto_pick.min_score, prefs.apply.auto_pick.min_cv_match = 60, 50
    prefs.location.near_home[0].max_commute_km = 15
    j = job(title="Engineering Manager", location="Bengaluru")
    j.source, j.apply_how = "naukri", "one-click"
    v = score.Verdict(score=70, top_title=True, cv_share=0.8, location_bucket="check location")
    assert score.auto_pick_ok(j, v, prefs) == "place not confirmed"
    assert score.auto_pick_ok(j, v, prefs, km=9) == ""
    assert score.auto_pick_ok(j, v, prefs, km=21) == "place not confirmed"
    prefs.apply.auto_pick.city_without_area = True
    assert score.auto_pick_ok(j, v, prefs) == ""
    j.location = "Bengaluru, Pune"
    assert score.auto_pick_ok(j, v, prefs) == "place not confirmed"


def test_auto_pick_counts_per_site():
    from jobhunter.__main__ import _per_site
    rows = [{"source": s, "n": i} for i, s in enumerate(["naukri", "naukri", "hirist", "naukri", "iimjobs", "hirist"])]
    assert [r["n"] for r in _per_site(rows, 2)] == [0, 1, 2, 4, 5]


def test_same_job_on_two_sites_is_picked_once():
    from jobhunter.__main__ import _maybe_same
    assert _maybe_same("Senior Engineering Manager", "Senior Engineering Manager - Billing Platform")
    assert not _maybe_same("Engineering Manager", "Principal Architect")


def test_current_employer_written_without_spaces_is_excluded():
    from jobhunter import rules
    from test_collect import PREFS, job
    prefs = PREFS.model_copy(deep=True)
    prefs.companies.exclude_companies = ["Acme Bank"]
    j = job()
    j.company = "AcmeBank"
    assert rules.excluded(j, prefs)


# ---------- Naukri profile refresh: every 2-3 days, and the tracker (1 Jan 2027) ----------

from datetime import date as _date

from jobhunter import naukri_profile


def _tracker(monkeypatch, rows, mode="on", days=(2, 3), today=_date(2027, 1, 10)):
    from types import SimpleNamespace
    monkeypatch.setattr(naukri_profile, "log_rows", lambda settings, cid: rows)
    c = SimpleNamespace(id="PR-MS", prefs=SimpleNamespace(apply=SimpleNamespace(profile_refresh=mode, profile_edit_days=days)))
    return naukri_profile.tracker(None, c, today)


def test_profile_edit_due_after_the_gap(monkeypatch):
    rows = [{"date": "2027-01-08", "mode": "on", "edited": "yes", "next edit on": "2027-01-11"},
            {"date": "2027-01-09", "mode": "on", "edited": "no", "next edit on": "2027-01-11"}]
    monkeypatch.setattr(naukri_profile, "log_rows", lambda settings, cid: rows)
    assert naukri_profile.next_edit(None, "PR-MS") == _date(2027, 1, 11)
    t = _tracker(monkeypatch, rows)
    assert t["edits_7_days"] == 1 and t["next_edit"] == "2027-01-11" and not t["warning"]


def test_unconfirmed_edit_is_due_again_and_warned(monkeypatch):
    rows = [{"date": "2027-01-09", "mode": "on", "edited": "tried", "summary": "saved - NOT confirmed", "cv": "sent"}]
    monkeypatch.setattr(naukri_profile, "log_rows", lambda settings, cid: rows)
    assert naukri_profile.next_edit(None, "PR-MS") is None
    assert "not confirmed" in _tracker(monkeypatch, rows)["warning"]


def test_tracker_warns_when_edits_stop(monkeypatch):
    rows = [{"date": "2027-01-02", "mode": "on", "edited": "yes", "next edit on": "2027-01-04"},
            {"date": "2027-01-09", "mode": "on", "edited": "no", "next edit on": "2027-01-04"}]
    assert "no confirmed edit since" in _tracker(monkeypatch, rows)["warning"]
    assert "not run since" in _tracker(monkeypatch, rows[:1] + [dict(rows[1], date="2027-01-06", edited="yes",
                                                                       **{"next edit on": "2027-01-08"})])["warning"]
    assert _tracker(monkeypatch, [], mode="check")["warning"] == ""


def test_profile_edit_days_must_make_sense():
    import pytest
    from jobhunter.config import load_candidate, load_settings
    apply = load_candidate("PR-MS", load_settings()).prefs.apply
    assert apply.profile_refresh == "on" and apply.profile_edit_days == (2, 3)
    base = apply.model_dump()
    with pytest.raises(Exception):
        type(apply)(**dict(base, profile_edit_days=[3, 2]))
