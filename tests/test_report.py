import csv
import json
import re

from jobhunter import report

COLS = ["date_found", "score", "title", "company", "url", "reason", "status"]


def put(folder, name, rows):
    with (folder / name).open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, COLS)
        w.writeheader()
        w.writerows(rows)


def test_all_days_merged_first_date_kept(tmp_path):
    put(tmp_path, "jobs_2026-12-11.csv", [
        {"date_found": "2026-12-11", "score": 70, "title": "EM", "company": "A", "url": "https://a/1"}])
    put(tmp_path, "jobs_2026-12-12.csv", [
        {"date_found": "2026-12-12", "score": 75, "title": "EM", "company": "A", "url": "https://a/1"},
        {"date_found": "2026-12-12", "score": 90, "title": "Head", "company": "B", "url": "https://b/2"}])
    put(tmp_path, "dropped_2026-12-12.csv", [
        {"date_found": "2026-12-12", "score": 99, "title": "Arabic EM", "company": "C",
         "url": "https://c/3", "reason": "'-DROPPED: language"}])
    put(tmp_path, "other_titles_2026-12-11.csv", [])  # old file kind, ignored
    rows = report.load_rows(tmp_path)
    assert [r["url"] for r in rows] == ["https://b/2", "https://a/1", "https://c/3"]  # listed first
    a = rows[1]
    assert a["date_found"] == "2026-12-11" and a["score"] == "75" and a["last_seen"] == "2026-12-12"
    assert rows[2]["dropped"] and rows[2]["reason"] == "-DROPPED: language"


def test_job_text_cannot_break_out_of_the_page(tmp_path, monkeypatch):
    put(tmp_path, "jobs_2026-12-12.csv", [
        {"date_found": "2026-12-12", "score": 80, "title": "</script><script>alert(1)</script>",
         "company": "X", "url": "https://x/1"}])

    class S:
        def output(self, _):
            return tmp_path

    class C:
        id = "Test-XX"

        class prefs:
            class candidate:
                full_name = "Test"

    page = report.write(S(), C()).read_text(encoding="utf-8")
    blob = re.search(r'<script id="data" type="application/json">(.*?)</script>', page, re.S).group(1)
    assert "<" not in blob
    assert json.loads(blob)["rows"][0]["title"].startswith("</script>")
