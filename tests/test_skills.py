"""Skills engine (scoring 3): leadership practices."""
from jobhunter import skills


def test_practice_skills_do_not_count_towards_the_three_needed():
    # Agile, stakeholders and roadmaps fit almost any job: they alone must not make a job relevant.
    ad = ("Requirements: agile delivery, stakeholder management, roadmap planning, people management "
          "and mentoring of a global team across time zones. Combustion engine design experience.")
    rated = {"agile delivery": 4, "stakeholder management": 5, "delivery management": 4,
             "people leadership": 5, "global delivery": 4, "java and spring boot": 4}
    an = skills.analyse("Principal Engineer", ad, rated)
    assert an.relevant == 0
    assert an.share == 1.0
