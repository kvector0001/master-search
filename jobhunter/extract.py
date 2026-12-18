"""Facts read from an ad for the jobs page: the pay it states (shown in INR LPA) and the perks it
mentions. Plain patterns; nothing is guessed when the ad does not say. (Requested 16-17 Dec 2026.)
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from .cvmatch import plain_text

# ---------- perks ----------

PERKS = [
    ("Work from home", r"work from home|\bwfh\b|remote[- ]first|fully remote|work remotely"),
    ("Health insurance", r"health insurance|medical insurance|medical cover(age)?|health cover(age)?|"
                         r"health benefits"),
    ("Stock / ESOP", r"\besops?\b|stock options?|\brsus?\b|equity (grant|package|compensation|stake|award)"),
    ("Bonus", r"annual bonus|performance bonus|joining bonus|sign[- ]on bonus|bonus plan|"
              r"variable pay|incentive plan"),
    ("Flexible hours", r"flexible (working )?hours|flexi(ble)? timings?|flexible schedule"),
    ("Learning budget", r"learning (and development |& development )?(budget|allowance|stipend)|"
                        r"training budget|education allowance|certification (support|reimbursement)"),
    ("Parental leave", r"parental leave|maternity|paternity"),
    ("Relocation support", r"relocation (assistance|support|package|allowance)"),
    ("Wellness", r"wellness|gym membership|mental health (support|benefit)"),
    ("Retirement / PF", r"provident fund|pension|401\(?k\)?|retirement (plan|benefits)|gratuity"),
    ("Generous leave", r"unlimited (pto|leave|vacation)|\b(2\d|3\d) days (of )?(paid )?(leave|vacation|pto)"),
    ("Meals / transport", r"free (meals|lunch|food)|cab facility|transport facility|meal allowance"),
]


def perks(text: str) -> list[str]:
    t = plain_text(text)
    return [name for name, pattern in PERKS if re.search(pattern, t, re.I)]


# ---------- pay ----------

CURRENCY = {"₹": "INR", "rs": "INR", "inr": "INR", "$": "USD", "us$": "USD", "usd": "USD",
            "€": "EUR", "eur": "EUR", "£": "GBP", "gbp": "GBP", "aed": "AED", "sar": "SAR",
            "qar": "QAR", "sgd": "SGD", "s$": "SGD", "cad": "CAD", "aud": "AUD", "chf": "CHF",
            "bhd": "BHD", "omr": "OMR", "kwd": "KWD"}
GULF = {"AED", "SAR", "QAR", "BHD", "OMR", "KWD"}
_NUM = r"\d[\d,]*(?:\.\d+)?"
_CURRENCIES = r"₹|rs\.?|inr|us\$|s\$|\$|usd|€|eur|£|gbp|aed|sar|qar|sgd|cad|aud|chf|bhd|omr|kwd"
_RANGE = rf"(?<![\w$])(?P<cur>{_CURRENCIES})\s?(?P<a>{_NUM})\s?(?P<ka>[km]\b)?" \
         rf"(?:\s?(?:-|–|—|to)\s?(?:(?:{_CURRENCIES})\s?)?(?P<b>{_NUM})\s?(?P<kb>[km]\b)?)?"
_UNIT = r"lpa|l\.\s?p\.\s?a\.?|lakhs?|lacs?|crores?|cr|l"
# "40-60 LPA", "45 LPA to 1.2 Cr", "50L-70L", "60 L.P.A.", "1.2 Cr"
LAKH = rf"(?<![\w.])(?P<a>{_NUM})\s?(?P<ua>{_UNIT})?(?![a-z])\s?(?:(?:-|–|—|to)\s?(?P<b>{_NUM})\s?)?" \
       rf"(?P<unit>{_UNIT})(?![a-z])"


@dataclass
class Pay:
    low_lpa: float
    high_lpa: float
    as_written: str
    currency: str
    note: str = ""

    def shown(self) -> str:
        def num(x: float, crore: bool) -> str:
            return f"{x / 100:.2f}".rstrip("0").rstrip(".") if crore else f"{x:.0f}"
        crore = self.low_lpa >= 100
        lo = num(self.low_lpa, crore)
        hi = num(self.high_lpa, self.high_lpa >= 100)
        if self.high_lpa >= 100 and not crore:
            span = f"{lo} LPA–{hi} Cr"          # e.g. 80 LPA-1.2 Cr
        else:
            span = (lo if lo == hi else f"{lo}–{hi}") + (" Cr" if crore else " LPA")
        text = f"₹{span}"
        if self.currency != "INR":
            text = f"≈ {text} (from {self.as_written})"
        return text + (f"; {self.note}" if self.note else "")


def _num(s: str) -> float:
    return float(s.replace(",", ""))


def _period(after: str) -> tuple[float, str]:
    a = after.lower()
    if re.search(r"^\W{0,3}(per|an|a|/)\s?(hour|hr)\b|^\W{0,3}hourly", a):
        return 2080, "per hour"
    if re.search(r"^\W{0,3}(per|a|/)\s?(month|mo)\b|^\W{0,3}monthly|^\W{0,3}p\.?m\.?\b", a):
        return 12, "per month"
    return 1, ""


def pay(text: str, rates: dict[str, float], remote_india: bool = False) -> Pay | None:
    """The pay the ad states, as yearly INR lakhs. None when not stated or not readable."""
    t = plain_text(text)
    # Rupees in lakhs or crores: "40-60 LPA", "INR 45 Lacs", "1.2 Cr".
    for m in re.finditer(LAKH, t, re.I):
        near = t[max(0, m.start() - 40):m.end() + 12].lower()
        per_year = re.fullmatch(r"lpa|l\.\s?p\.\s?a\.?", m["unit"].lower())
        if not per_year and not re.search(r"ctc|salary|pay\b|package|compensation|remuneration|budget|₹|"
                                          r"\binr\b|\brs\b|per annum|p\.\s?a\.?|\bpa\b", near):
            continue    # "3 lakh users" is not pay
        if m["ua"] and not m["b"]:
            continue    # "5 L 10 L" style noise, not one amount
        def scale(u):
            return 100 if u.lower().startswith("cr") else 1
        k_hi = scale(m["unit"])
        k_lo = scale(m["ua"]) if m["ua"] else k_hi
        lo, hi = _num(m["a"]) * k_lo, _num(m["b"] or m["a"]) * k_hi
        if 1 <= lo <= hi <= 2000:
            return Pay(lo, hi, " ".join(m[0].split()), "INR")
    # Other currencies (and rupees written in full): "$150,000 - $180,000", "USD 150k", "AED 45,000 per month".
    for m in re.finditer(_RANGE, t, re.I):
        cur = CURRENCY.get(m["cur"].lower().rstrip("."))
        rate = 1e-5 if cur == "INR" else (rates.get(cur, 0) / 1e5 if cur else 0)
        if not rate:
            continue
        if "m" in ((m["ka"] or "") + (m["kb"] or "")).lower():
            continue    # "$5M", "USD 20m": funding or revenue, not a salary
        def amount(n, k):
            return _num(n) * (1000 if (k or "").lower() == "k" else 1e6 if (k or "").lower() == "m" else 1)
        lo = amount(m["a"], m["ka"])
        hi = amount(m["b"], m["kb"] or m["ka"]) if m["b"] else lo
        times, period = _period(t[m.end():m.end() + 25])
        note = ""
        if cur in GULF and not period and hi < 100_000:
            times, note = 12, "assumed monthly"
        lo, hi = lo * times, hi * times
        if cur == "INR":
            ok = 100_000 <= lo <= hi <= 200_000_000
        else:
            ok = 5_000 <= lo <= hi <= 1_000_000
        if not ok:
            continue
        if cur == "USD" and remote_india:
            note = "US pay band, may differ for India hires"
        written = " ".join(m[0].split()) + (f" {period}" if period else "")
        return Pay(lo * rate if cur != "INR" else lo / 1e5, hi * rate if cur != "INR" else hi / 1e5,
                   written, cur, note)
    return None
