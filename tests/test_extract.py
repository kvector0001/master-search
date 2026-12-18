"""Pay (shown in INR LPA) and perks read from ad text."""
import pytest

from jobhunter import extract

RATES = {"USD": 92.30, "EUR": 98.86, "GBP": 117.91, "AED": 25.13, "SGD": 70.91}


def shown(text, remote=False):
    p = extract.pay(text, RATES, remote_india=remote)
    return p.shown() if p else None


@pytest.mark.parametrize("text, expect", [
    ("CTC: 40-60 LPA", "₹40–60 LPA"),
    ("Salary: 45 Lacs PA.", "₹45 LPA"),
    ("Experience: 15-20 Yrs. Salary: 50-80 Lacs PA.", "₹50–80 LPA"),
    ("Budget up to 1.2 Cr", "₹1.2 Cr"),
    ("INR 50,00,000 per annum", "₹50 LPA"),
])
def test_rupee_pay(text, expect):
    assert shown(text) == expect


@pytest.mark.parametrize("text", [
    "12+ years experience, 3 lakh users",
    "We serve 10 crore customers",
    "Raised $20M in Series B",
    "Diversity, equity and inclusion matter to us",
    "",
])
def test_not_pay(text):
    assert shown(text) is None


def test_usd_range_converted_and_flagged_for_remote_india():
    s = shown("Base pay: USD 150k–180k", remote=True)
    assert s.startswith("≈ ₹1.38–1.66 Cr") and "USD 150k–180k" in s and "US pay band" in s
    assert "US pay band" not in shown("Base pay: USD 150k–180k", remote=False)


def test_hourly_and_monthly():
    hourly = extract.pay("$100 per hour", RATES)
    assert round(hourly.low_lpa) == round(100 * 2080 * 92.30 / 1e5)
    aed = extract.pay("AED 45,000 per month", RATES)
    assert round(aed.low_lpa) == round(45000 * 12 * 25.13 / 1e5)
    assumed = extract.pay("Package AED 40,000", RATES)
    assert "assumed monthly" in assumed.shown()


def test_euro_range_crossing_a_crore():
    assert shown("€80k-€120k").startswith("≈ ₹79 LPA–1.19 Cr")


def test_perks():
    found = extract.perks("We offer health insurance, ESOPs, flexible working hours and a learning budget. "
                          "Work from home twice a week.")
    assert {"Health insurance", "Stock / ESOP", "Flexible hours", "Learning budget", "Work from home"} <= set(found)
    assert extract.perks("We value diversity, equity and inclusion; a bonus if you know Go.") == []


def test_report_lists_runs(tmp_path, monkeypatch):
    from jobhunter import report
    for day in ("2026-12-10", "2026-12-17", "2026-12-15"):
        (tmp_path / f"jobs_{day}.csv").write_text("date_found,url\n", encoding="utf-8")
    (tmp_path / "dropped_2026-12-17.csv").write_text("date_found,url\n", encoding="utf-8")
    runs = sorted({m.group(2) for p in tmp_path.glob("*.csv") if (m := report.FILE.match(p.name))}, reverse=True)
    assert runs == ["2026-12-17", "2026-12-15", "2026-12-10"]


def test_millions_are_not_salary():
    assert shown("We raised $5M to build payroll") is None
    assert shown("Series B: USD 20m") is None
