"""Recruiter-question answers come only from the preferences (answers.py, 23 Dec 2026)."""
from types import SimpleNamespace

from jobhunter.answers import answer

JAVA_OPTS = ["No experience", "<6 years", "6-12 years", "12-15 years", "15-18 years", "18-21 years",
             "21-24 years", ">24 years"]


def prefs(**years):
    return SimpleNamespace(
        screening_answers={"total_experience": "20 years", "notice_period": "60 days",
                           "willing_to_relocate": "No", "expected_ctc": None},
        skills={4: ["java and spring boot"], 3: ["kafka and messaging"], -1: ["python"]},
        skill_years=years)


def test_years_only_from_the_list():
    p = prefs(**{"java and spring boot": 19, "people leadership": 8, "T24": None})
    assert answer("How many years of experience do you have in Java ?", JAVA_OPTS, p) == "18-21 years"
    assert answer("How many years of experience do you have in Engineering Management?", [], p) == "8"
    assert answer("How many years of experience do you have in T24/Temenos?", [], p) is None   # blank
    assert answer("How many years of experience do you have in Python?", [], p) is None       # not listed
    assert answer("How many years of total experience do you have?", [], p) == "20"
    assert answer("How many years of experience do you have in Java?", JAVA_OPTS, prefs(**{"java": 30})) == ">24 years"


def test_fixed_facts_and_yes_no():
    p = prefs()
    assert answer("What is your notice period?", [], p) == "60 days"
    assert answer("Are you willing to relocate to Pune?", ["Yes", "No"], p) == "No"
    assert answer("What is your expected CTC?", [], p) is None          # blank in the file: ask the person
    assert answer("Do you have experience in Kafka?", ["Yes", "No"], p) == "Yes"
    assert answer("Do you have experience in Python?", ["Yes", "No"], p) is None    # a "no" is never sent
    assert answer("Do you have experience leading development of software-intensive products in Mining, "
                  "Industrial Automation, Fleet Management?", ["yes", "no", "Skip this question"], p) is None
    assert answer("Tell us about your biggest achievement", [], p) is None


def test_question_jobs_are_retried_once_answering_is_on():
    from jobhunter.apply_jobs import NEEDS_INPUT, Pick, to_do
    old = {"url": "u1", "site": "naukri", "status": NEEDS_INPUT, "on": "2026-12-23",
           "detail": "recruiter questions: open the job, answer and submit"}
    other = {"url": "u2", "site": "naukri", "status": NEEDS_INPUT, "on": "2026-12-23",
             "detail": "no apply button found on the job page"}
    picks = [Pick("u1", "naukri"), Pick("u2", "naukri")]
    assert to_do(picks, [old, other], 15, "2026-12-24", ["naukri"]) == []
    assert [p.url for p in to_do(picks, [old, other], 15, "2026-12-24", ["naukri"], "check")] == ["u1"]
    checked = dict(old, detail="recruiter questions (check only, nothing sent): would answer x -> 8")
    assert to_do(picks, [old, other, checked], 15, "2026-12-24", ["naukri"], "check") == []
    assert [p.url for p in to_do(picks, [old, other, checked], 15, "2026-12-24", ["naukri"], "on")] == ["u1"]
