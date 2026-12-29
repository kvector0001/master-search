from jobhunter.collectors.inbox_status import parse


def test_rejection_from_company():
    g = parse("talent@careers.example.com", "Example India", "Important information about your application to Example India",
              "Thank you for your interest in our Head of Engineering (India) opportunity. After careful review, we've decided "
              "to move forward with other candidates whose experience more closely aligns.", "2026-12-28")
    assert g.kind == "Rejected" and g.company == "Example India" and g.title == "Head of Engineering (India)"


def test_application_sent_is_not_a_reply():
    assert parse("jobs-noreply@linkedin.com", "LinkedIn", "Your application was sent to Acme", "Your application was sent",
                 "2026-12-20") is None


def test_alert_is_not_a_reply():
    assert parse("alerts@iimjobs.com", "iimjobs", "Acme: Director - Engineering | Apply Now", "interview tips", "2026-12-20") is None


def test_recruiter_interest_and_invite():
    g = parse("info@naukri.com", "Naukri", "2 recruiter(s) expressed interest in your Naukri profile", "...", "2026-12-22")
    assert g.kind == "Recruiter interest" and g.site == "naukri"
    g = parse("noreply@naukri.com", "IZMO LTD.", "Job | Engineering Manager Java in [Bengaluru]",
              "Job invite from recruiter. Apply now!", "2026-12-22")
    assert g.kind == "Recruiter interest" and g.company == "IZMO LTD" and g.title == "Engineering Manager Java"


def test_interview_invite():
    g = parse("hr@acme.com", "Acme Careers", "Interview invitation - Engineering Manager",
              "We would like to schedule an interview with you.", "2026-12-29")
    assert g.kind == "Interview"
