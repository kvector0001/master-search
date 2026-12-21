"""Scoring 3 (skills first). Made-up ads and a made-up skill profile; no candidate data."""
from jobhunter import distance, skills

RATED = {"payments": 5, "java and spring boot": 4, "microservices": 4, "solution architecture": 4,
         "private cloud and kubernetes": 4, "react": 3, "ci/cd": 3, "public cloud": 1, "node.js": 1,
         ".net": -1, "c++": -1, "ruby": -1, "data engineering": -1, "ml and data science": -1}

BUILD = ("We build payment platforms. You will lead the design of Java and Spring Boot microservices, "
         "own the solution architecture and run them on Kubernetes with CI/CD pipelines. ")


def test_strong_match_has_a_high_share_and_no_gaps():
    an = skills.analyse("Engineering Manager", "Requirements:\n" + BUILD * 2, RATED)
    assert an.share > 0.8 and not an.gaps and not an.drop and an.relevant >= 3
    assert "payments" in an.matches


def test_minus_one_skill_as_a_must_have_drops():
    ad = BUILD + "\nRequirements:\nStrong experience with C++ services."
    assert skills.analyse("Engineering Manager", ad, RATED).drop == "needs c++"


def test_minus_one_skill_in_the_title_drops():
    assert "ruby" in skills.analyse("Engineering Manager - Ruby on Rails", BUILD, RATED).drop


def test_minus_one_skill_as_a_main_ask_costs_ten_points():
    ad = BUILD + "\nResponsibilities:\nYou will also look after our C++ pricing services."
    an = skills.analyse("Engineering Manager", ad, RATED)
    assert not an.drop and any(p == -10 for _, p in an.minus)


def test_minus_one_skill_as_a_plus_does_nothing():
    an = skills.analyse("Engineering Manager", BUILD + "\nC++ is a plus.", RATED)
    assert not an.drop and not an.minus


def test_or_alternative_is_met_by_the_skill_he_has():
    an = skills.analyse("Engineering Manager", BUILD + "\nMust have strong experience in Java or .NET.", RATED)
    assert ".net" not in an.asked and not an.minus


def test_rated_one_must_have_caps_the_score():
    an = skills.analyse("Engineering Manager", BUILD + "\nMust have: strong hands-on experience with AWS.", RATED)
    assert an.cap == 59 and "public cloud" in an.gaps


def test_ai_slash_machine_learning_is_not_an_ml_job():
    an = skills.analyse("Engineering Manager", BUILD + "\nProven delivery of AI/Machine Learning features.", RATED)
    assert not an.drop


def test_board_skill_tags_are_not_requirements():
    an = skills.analyse("Engineering Manager", BUILD + "\nSkills: aws, azure, node.js, java", RATED)
    assert an.cap is None and not an.gaps


def test_non_software_job_is_dropped():
    ad = ("Lead the process engineering team for our wastewater treatment plants: hydraulic design, "
          "sludge handling, reverse osmosis and desalination units, PLC and SCADA upgrades.")
    assert "not a software job" in skills.wrong_kind("Engineering Manager", ad)


def test_support_heavy_job_is_dropped_but_one_mention_is_not():
    ad = ("Own incident management, problem management, major incident calls, root-cause analysis, "
          "escalations, monitoring and service health for the run operations team.")
    assert "support" in skills.wrong_kind("Engineering Manager", ad)
    assert not skills.wrong_kind("Engineering Manager", BUILD * 3 + "You will also handle escalations.")


def test_straight_line_distance():
    assert 8 < distance.straight_km(12.97, 77.75, 12.97, 77.66) < 11


def test_job_missing_from_two_later_reads_might_be_closed(tmp_path):
    from jobhunter import report
    head = "date_found,score,title,company,url,source\n"
    days = {"2026-12-10": ["a", "b"], "2026-12-11": ["b"], "2026-12-12": ["b"]}
    for day, jobs in days.items():
        (tmp_path / f"jobs_{day}.csv").write_text(
            head + "".join(f"{day},70,Job {j},Co {j},https://x/{j},himalayas\n" for j in jobs), encoding="utf-8")
    gone = {r["url"]: r["gone"] for r in report.load_rows(tmp_path)}
    assert gone == {"https://x/a": "2026-12-10", "https://x/b": ""}


def test_mandatory_or_primary_next_to_a_skill_is_a_must_even_in_a_run_on_ad():
    # One long run-on line (as Naukri sends it): the cue right after the skill still counts.
    ad = BUILD + " Core technologies " + "and more " * 30 + "Node.js (primary), React exposure preferred and more " * 2
    an = skills.analyse("Head of Engineering", ad, RATED)
    assert an.asked["node.js"].firm and an.cap == 59


def test_cannot_do_skill_in_board_tags_costs_points():
    an = skills.analyse("Engineering Manager", BUILD + "\nSkills: C++, Java", RATED)
    assert any(p == -10 for _, p in an.minus)


def test_plus_meaning_also_is_not_a_nice_to_have():
    an = skills.analyse("Engineering Manager", BUILD + "\nYou will run Java services plus Ruby workers for billing.", RATED)
    assert any(p == -10 for _, p in an.minus)


def test_people_signs_count():
    assert skills.people_signs("You own hiring, mentoring engineers and performance reviews.") >= 3
    assert skills.people_signs("Write Java services and review designs.") == 0
