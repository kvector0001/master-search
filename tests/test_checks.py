from datetime import date, timedelta

from jobhunter.checks import Checks

DAY = date(2026, 12, 14)


def test_new_company_is_always_due(tmp_path):
    assert Checks(tmp_path / "c.sqlite").due("acme", DAY)


def test_quiet_company_backs_off_to_weekly(tmp_path):
    book = Checks(tmp_path / "c.sqlite")
    waits = []
    for _ in range(5):
        s = book.record("acme", "Acme", "quiet", DAY)
        waits.append((s.next_read - DAY).days)
    assert waits == [2, 4, 7, 7, 7]
    assert not book.due("acme", DAY + timedelta(days=6))
    assert book.due("acme", DAY + timedelta(days=7))


def test_useful_jobs_reset_to_daily(tmp_path):
    book = Checks(tmp_path / "c.sqlite")
    book.record("acme", "Acme", "quiet", DAY)
    book.record("acme", "Acme", "quiet", DAY)
    s = book.record("acme", "Acme", "useful", DAY)
    assert (s.next_read - DAY).days == 1 and s.quiet_runs == 0
    s = book.record("acme", "Acme", "quiet", DAY)
    assert (s.next_read - DAY).days == 2  # back-off starts again from the bottom


def test_blocked_and_unreadable_wait_longer(tmp_path):
    book = Checks(tmp_path / "c.sqlite")
    assert (book.record("a", "A", "blocked", DAY).next_read - DAY).days == 7
    assert (book.record("b", "B", "unsupported", DAY).next_read - DAY).days == 30
    assert (book.record("c", "C", "error", DAY).next_read - DAY).days == 1


def test_state_survives_reopening(tmp_path):
    Checks(tmp_path / "c.sqlite").record("acme", "Acme", "blocked", DAY, "403")
    s = Checks(tmp_path / "c.sqlite").get("acme")
    assert s.outcome == "blocked" and s.detail == "403"
