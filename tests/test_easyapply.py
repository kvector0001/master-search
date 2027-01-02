"""Easy-apply skips poor fits among the sites' own matches (2 Jan 2027, user)."""
from jobhunter import easyapply
from jobhunter.collectors.ats import Job
from jobhunter.config import Dealbreaker, load_candidate, load_settings

GOOD = ("We need a leader with strong experience in Java and Spring Boot. Must have built microservices "
        "and REST APIs at scale. Proven experience with Kafka messaging. You will lead and grow teams of "
        "engineers, hiring and coaching them.")


def _prefs():
    """A person's settings with a fixed skills list, so the test does not follow real ratings."""
    p = load_candidate("PR-MS", load_settings()).prefs
    return p.model_copy(update={
        "skills": {5: ["java and spring boot", "microservices", "kafka and messaging", "people leadership"],
                   1: ["public cloud"], -1: ["python"]},
        "dealbreakers": [Dealbreaker(name="ML research", title_has=["data scientist"])]})


def _job(title, text=GOOD):
    return Job(source="iimjobs", external_id="1", title=title, company="Acme", company_country="",
               location="Bengaluru", remote=False, url="https://example.com/1", description=text)


def test_a_good_fit_is_kept():
    assert easyapply.why_skip(_job("Engineering Manager"), _prefs()) == ""


def test_never_list_title_is_skipped():
    assert easyapply.why_skip(_job("Lead Data Scientist"), _prefs()).startswith("never list")


def test_skill_rated_minus_one_in_the_title_is_skipped():
    assert "rated -1" in easyapply.why_skip(_job("Python Engineering Manager"), _prefs())


def test_must_have_rated_low_is_skipped():
    why = easyapply.why_skip(_job("Engineering Manager", GOOD + "\n\nRequirements:\nMust have strong experience in AWS and Azure."), _prefs())
    assert why.startswith("must-have rated low") and "public cloud" in why


def test_must_have_not_in_the_skills_list_is_skipped():
    text = GOOD + "\n\nRequirements:\nMust have strong experience in business intelligence and KPI dashboards."
    assert easyapply.why_skip(_job("Engineering Manager", text), _prefs()).startswith("asks skills not in the list")


def test_a_skill_not_in_the_list_but_only_mentioned_does_not_skip():
    text = GOOD + " Exposure to dashboards is a plus."
    assert easyapply.why_skip(_job("Engineering Manager", text), _prefs()) == ""


def test_too_few_of_the_persons_skills_is_skipped():
    assert "needs 3" in easyapply.why_skip(_job("Engineering Manager", "Lead engineers and hire them."), _prefs())
