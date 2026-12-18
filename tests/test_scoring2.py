"""Scoring 2: role fit, preference fit, CV match, experience fit (score.py, cvmatch.py)."""
import re
from pathlib import Path

from jobhunter import cvmatch, score
from jobhunter.config import load_candidate, load_settings

from test_collect import PREFS, job

PR_CAND = load_candidate("PR-MS", load_settings())


def test_words_and_pairs_keep_tech_names():
    t = cvmatch.terms("Lead Cash Management & payments (ISO 20022); Node.js, C#, 15+ years in 2024.")
    assert {"cash management", "payment", "20022", "node.js", "c#"} <= set(t)
    assert "15+" not in t and "2024" not in t and "years" not in t


def test_rare_words_outweigh_common_ones():
    cvmatch.set_corpus(["We value delivery and great teams."] * 20 + ["Kafka streaming."])
    keys = dict(cvmatch.key_terms("Delivery. Delivery. Delivery. Kafka."))
    assert keys["kafka"] > keys["delivery"]


def test_cv_match_ranks_and_lists_missing_terms():
    cvmatch.set_corpus([])
    cv = cvmatch.Cv.of("Led payments platform teams on Kubernetes.")
    close = cvmatch.match("Payments platform on Kubernetes and Kafka.", cv)
    far = cvmatch.match("Bake bread and pastries for the morning shift.", cv)
    assert close.similarity > far.similarity and far.share == 0 and close.missing == ["Kafka"]


def test_both_cvs_are_read_and_the_best_is_chosen():
    cvs = cvmatch.candidate_cvs(PR_CAND.folder, PR_CAND.prefs)
    assert len(cvs) == 2 and all(len(cv.counts) > 100 for cv in cvs.values())
    v = score.full_check(job(description="12+ years of experience. Lead the agentic AI and LLM "
                                         "platform: GenAI agents, RAG, evaluation, prompt design."),
                         PREFS, cvs, version=2)
    assert v.cv_match.startswith("Principal AI") and v.cv_variant.endswith("Principal_AI.docx")


def test_experience_fit_is_graded():
    fit = lambda ask: score.experience_fit(ask, PREFS)[0]          # PR has 20 years
    assert fit((15, None)) == 1.0 and fit((12, 20)) == 1.0
    assert fit((10, None)) < 1.0 and fit((5, 8)) < fit((10, None))
    assert fit(None) == 0.5


def test_top_titles_get_full_role_fit():
    prefs = PREFS.model_copy(deep=True)
    prefs.match.top_titles = ["Head of Engineering"]
    assert score.role_fit(job(title="Head of Engineering"), prefs)[0] == 1.0
    assert score.role_fit(job(title="Engineering Manager"), prefs)[0] == score.OTHER_TITLE


def test_unstated_pay_gets_half_and_low_pay_none():
    prefs = PREFS.model_copy(deep=True)
    prefs.compensation.min_ctc_inr_lpa = 60
    fit = lambda text: score.preference_fit(job(description=text), prefs, text,
                                            score.quick_check(job(), prefs))[0]
    assert fit("Pay 80 LPA") > fit("Pay not stated") > fit("Pay 30 LPA")


def test_score2_is_the_sum_of_the_parts_shown():
    v = score.full_check(job(), PREFS, cvmatch.candidate_cvs(PR_CAND.folder, PR_CAND.prefs), version=2)
    points = [int(p) for p in re.findall(r"([+-]\d+)(?:;|$)", v.reason)]
    assert v.score == max(0, min(100, sum(points))) and v.reason.startswith("role:")


def test_preferred_years_do_not_hide_a_lower_minimum():
    ad = ("Minimum requirements: 8+ years of experience in security engineering. 4+ years of "
          "experience in cloud. Preferred qualifications: 10+ years of experience in platforms.")
    assert score.years_asked(ad) == (8, None)
    assert score.years_asked("Nice to have: 10+ years of experience in fintech.") == (10, None)
    assert score.years_asked("12+ years of experience; 3+ years of experience leading teams") == (12, None)


def test_skills_the_cv_has_are_listed():
    cvmatch.set_corpus([])
    m = cvmatch.match("Java and Kubernetes on AWS, JavaScript front end; Kafka a plus.",
                      cvmatch.Cv.of("Java microservices on k8s and AWS."))
    assert m.found == ["Java", "AWS", "Kubernetes"] and m.missing == ["JavaScript", "Kafka"]


def test_stated_pay_below_the_minimum_drops_the_job():
    assert PREFS.compensation.min_ctc_inr_lpa == 70          # 18 Dec 2026: strict
    ad = "15+ years of experience. Java, microservices. CTC 50-65 LPA."
    assert score.full_check(job(description=ad), PREFS).dropped == "pay 65 LPA, below the minimum 70"
    assert not score.full_check(job(description=ad.replace("50-65", "70-90")), PREFS).dropped
    assert not score.full_check(job(description=ad.replace("CTC 50-65 LPA.", "")), PREFS).dropped  # not stated


def test_foreign_pay_is_converted_for_the_strict_filter():
    score.FX = {"USD": 92.3}
    ad = "15+ years of experience. Java, microservices. Salary: USD 60,000 - 70,000 per year."
    assert "below the minimum 70" in score.full_check(job(description=ad), PREFS).dropped
    score.FX = {}


def test_programme_manager_titles_are_dropped_for_pr():
    v = score.full_check(job(title="Vice President - Technology Program Manager"), PREFS)
    assert v.dropped == "dealbreaker: programme or support management"
