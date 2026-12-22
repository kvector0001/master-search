"""Each test edits a throwaway copy of the real config, so the shipped files are covered too."""
import shutil

import pytest
import yaml

from jobhunter import config as cfg

CID = "PR-MS"


@pytest.fixture
def root(tmp_path):
    shutil.copytree(cfg.ROOT / "config", tmp_path / "config",
                    ignore=shutil.ignore_patterns("*.json"))
    shutil.copytree(cfg.ROOT / "DATA" / CID, tmp_path / "DATA" / CID,
                    ignore=shutil.ignore_patterns("3_logins.env", "output"))
    edit(tmp_path / "config" / "settings.yaml", lambda d: d.update(active_candidates=[CID]))
    return tmp_path


def edit(path, change):
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    change(data)
    path.write_text(yaml.safe_dump(data), encoding="utf-8")


def prefs(root, cid=CID):
    return root / "DATA" / cid / cfg.PREFERENCES


def load(root, cid=CID):
    return cfg.load_candidate(cid, cfg.load_settings(root), root)


def test_shipped_config(root):
    c = load(root)
    points = {r.id: r.points for r in c.prefs.good_to_have}
    assert points["gulf_hq_employer"] == 10 and points["domain_match"] == 10
    near = c.prefs.location.near_home[0]
    assert c.prefs.location.remote and near.city == "bengaluru"
    assert near.other_in_city in ("flag_for_review", "accept")   # accept since 22 Dec 2026
    assert len(c.watch_list) >= 18  # the list grows as companies are added


def test_all_active_candidates_load():
    settings = cfg.load_settings()
    assert [c.id for c in cfg.load_active_candidates(settings)] == settings.active_candidates


@pytest.mark.parametrize("change, message", [
    (lambda d: d["apply"].update(daily_aply_cap=5), "daily_aply_cap"),
    (lambda d: d["apply"].update(auto_apply_on=["naukri", "linkedin"]), "cannot be auto-applied"),
    (lambda d: d["location"].update(allowed=["pune_near_home"]), "pune_near_home"),
    (lambda d: d["roles"]["ai_engineering"].update(cv="cv/none.docx"), "file not found"),
    (lambda d: d["good_to_have"][0].update(points="lots"), "use a number"),
    (lambda d: d.pop("languages"), "languages"),
    (lambda d: d["location"]["bengaluru_near_home"].update(accept_areas=[], other_bengaluru="reject"),
     "every onsite job"),
    (lambda d: d["candidate"].update(id="Someone-Else"), "folder is"),
])
def test_bad_preferences_are_explained(root, change, message):
    edit(prefs(root), change)
    with pytest.raises(cfg.ConfigError, match=message):
        load(root)


def test_second_candidate_needs_only_a_folder(root):
    shutil.copytree(root / "DATA" / CID, root / "DATA" / "Ravi-XY")
    edit(root / "config" / "settings.yaml", lambda d: d["active_candidates"].append("Ravi-XY"))
    settings = cfg.load_settings(root)

    def rename(d):
        d["candidate"]["id"] = "Ravi-XY"
    edit(prefs(root, "Ravi-XY"), rename)
    with pytest.raises(cfg.ConfigError, match="same email"):
        cfg.load_active_candidates(settings, root)

    def own_details(d):
        d["candidate"]["email"] = "ravi@example.com"
        loc = d["location"]
        area = loc.pop("bengaluru_near_home")
        area["other_pune"] = area.pop("other_bengaluru")
        loc["pune_near_home"] = area
        loc["allowed"] = ["pune_near_home"]
    edit(prefs(root, "Ravi-XY"), own_details)
    link = "https://docs.google.com/spreadsheets/d/abc_-1"
    edit(prefs(root), lambda d: d.update(sheet_url=link + "/edit?gid=0"))
    edit(prefs(root, "Ravi-XY"), lambda d: d.update(sheet_url=link + "?usp=sharing"))
    with pytest.raises(cfg.ConfigError, match="same sheet_url"):
        cfg.load_active_candidates(settings, root)
    edit(prefs(root, "Ravi-XY"), lambda d: d.update(sheet_url=link + "2/edit"))
    ravi = cfg.load_active_candidates(settings, root)[1]
    assert ravi.prefs.location.near_home[0].city == "pune" and not ravi.prefs.location.remote


def test_runtime_folder_in_onedrive_is_refused(root):
    edit(root / "config" / "settings.yaml",
         lambda d: d.update(runtime_folder="C:/Users/x/OneDrive - Contoso/run"))
    with pytest.raises(cfg.ConfigError, match="OneDrive"):
        cfg.load_settings(root)


def test_logins(root, monkeypatch):
    (root / "DATA" / CID / cfg.LOGINS).write_text("NAUKRI_PASSWORD=hunter2\nNAUKRI_EMAIL=abc\n")
    c = load(root)
    assert c.logins.NAUKRI_EMAIL == "abc" and "hunter2" not in repr(c)
    settings = cfg.load_settings(root)
    monkeypatch.setattr(cfg, "in_onedrive", lambda p: True)
    with pytest.raises(cfg.ConfigError, match="inside OneDrive"):
        cfg.load_candidate(CID, settings, root)


def test_watch_list_saved_by_excel(root):
    path = root / "DATA" / CID / "2_target_companies.csv"
    path.write_bytes("company,country,type,careers_url,notes\r\nCafé Bank,UAE,Bank,,\r\n,,,,\r\n".encode("cp1252"))
    assert [t.company for t in load(root).watch_list] == ["Café Bank"]
    path.write_text("company,country\nTabby,UAE\ntabby,UAE\n")
    with pytest.raises(cfg.ConfigError, match="twice"):
        load(root)


def test_dealbreakers_for_all_reach_every_candidate():
    from jobhunter.config import load_active_candidates, load_settings
    for c in load_active_candidates(load_settings()):
        assert any(d.name == "recruiting role" for d in c.prefs.dealbreakers), c.id
