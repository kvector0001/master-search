from jobhunter.collectors import jobfeed, naukri


def _item(**kw):
    d = {"id": 1691224, "title": "Evnek - Engineering Manager - AI & Data (12-20 yrs)", "introText": "<p>Lead <b>teams</b></p>",
         "min": 12, "max": 20, "tags": [{"name": "Engineering Management", "isMandatory": True}, {"name": "Kafka"}],
         "locations": [{"id": 3, "name": "Bangalore"}], "companyData": {"companyName": "Evnek"}, "applyUrl": "",
         "applied": 0, "hideSal": 1, "createdTime": 1797964200000}
    d.update(kw)
    return d


def test_feed_job_has_role_title_full_ad_and_must_haves():
    jobs, already = jobfeed.parse("hirist", {"data": [_item()]})
    j = jobs[0]
    assert already == 0 and j.source == "hirist" and j.title == "Engineering Manager - AI & Data"
    assert j.company == "Evnek" and j.location == "Bangalore" and j.apply_how == "one-click"
    assert "Lead teams" in j.description and "Engineering Management (mandatory)" in j.description
    assert "Experience: 12-20 years." in j.description
    assert j.url == "https://www.hirist.com/j/evnek-engineering-manager-ai-data-12-20-yrs-1691224"


def test_feed_skips_applied_and_marks_company_site():
    jobs, already = jobfeed.parse("iimjobs", {"data": [_item(applied=1), _item(id=2, applyUrl="https://x.example/apply",
                                                                          jobDetailUrl="https://www.iimjobs.com/j/x-2")]})
    assert already == 1 and len(jobs) == 1
    assert jobs[0].apply_how == "company site" and jobs[0].url == "https://www.iimjobs.com/j/x-2"


def test_naukri_recommended_found_anywhere_in_the_answer():
    data = {"recos": {"list": [{"title": "Engineering Manager", "jobId": "123", "companyName": "X",
                                "placeholders": [{"type": "location", "label": "Bengaluru"}]}]}}
    jobs = naukri.parse_recommended(data)
    assert len(jobs) == 1 and jobs[0].url == "https://www.naukri.com/job-listings-123" and jobs[0].location == "Bengaluru"
