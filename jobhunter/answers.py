"""Answers to recruiter questions on Naukri's apply chat, from the candidate's preferences only (23 Dec 2026).

Only fixed facts are answered: total years, years in a skill listed in `skill_years`, notice period,
current and expected pay, willing to relocate, current and preferred place, and yes/no "do you have
experience in X" for a skill rated 3+ (yes; a "no" is left to the person). Anything else returns None and the job stays
"Needs input" for the person: answers are never guessed (D3, revised 23 Dec 2026).
"""
from __future__ import annotations

import re

from .skills import groups

YEARS_Q = re.compile(r"how many years|years of (?:relevant |total |overall )?experience|experience in years|"
                     r"no\.? of years|number of years", re.I)
TOTAL = re.compile(r"\b(?:total|overall|relevant|professional|work|it|industry|software)\s+experience\b|"
                   r"experience (?:do you have )?(?:in total|overall)\s*\??$|years of experience do you have\s*\??$", re.I)
YES_NO_Q = re.compile(r"^\s*(?:do|have|are|did|can) you\b", re.I)
SIMPLE = [  # (question pattern, screening_answers key)
    (re.compile(r"notice period|how soon can you join|joining time|when can you join", re.I), "notice_period"),
    (re.compile(r"expected (?:ctc|salary|compensation|pay)|salary expectation|\bectc\b|salary are you expecting", re.I),
     "expected_ctc"),
    (re.compile(r"current (?:annual )?(?:ctc|salary|compensation|pay)|present (?:ctc|salary)|\byour ctc\b", re.I),
     "current_ctc"),
    (re.compile(r"relocat", re.I), "willing_to_relocate"),
    (re.compile(r"current (?:location|city)|where are you (?:currently )?(?:based|located)", re.I), "current_location"),
    (re.compile(r"preferred (?:location|city)|location preference", re.I), "preferred_location"),
]
# "Are you currently living in Bangalore?" / "Which location would you prefer to work from?" (26 Dec 2026)
LIVES_IN = re.compile(r"(?:living|based|located|staying|reside|residing)\s+in\s+([A-Za-z ]+?)\s*\??$", re.I)
WHERE_Q = re.compile(r"which (?:location|city)|prefer to work from|preferred (?:work )?location|location preference", re.I)
CITY_WORDS = {"bengaluru": ("bengaluru", "bangalore", "blr")}
# A question about a narrow field the preferences cannot know (mining, defence, a client's product).
TOPIC = re.compile(r"\b(?:in|with|on|of|for)\s+(.+?)\s*\??\s*$", re.I)


def _years(text: str | None) -> float | None:
    m = re.search(r"\d+(?:\.\d+)?", text or "")
    return float(m.group()) if m else None


def _skill(topic: str, skill_years: dict[str, int | None], rated: dict[str, int]):
    """(years, rating) for a skill named in a question; years None when not listed."""
    t = topic.casefold().strip(" ?.")
    for key, yrs in skill_years.items():
        if key.casefold() == t or re.search(rf"(?<!\w){re.escape(key.casefold())}(?!\w)", t):
            return yrs, rated.get(key.casefold())
    hits = [g for g in groups().values() if g.pattern.search(topic)]
    if len(hits) != 1:                     # none, or several (ambiguous): do not answer
        return None, None
    name = hits[0].name.casefold()
    return skill_years.get(name), rated.get(name)


def answer(question: str, options: list[str], prefs) -> str | None:
    """The answer text (or the option label to pick), or None to leave the question to the person."""
    q = re.sub(r"\s+", " ", question).strip()
    sa = {k: v for k, v in (prefs.screening_answers or {}).items() if v not in (None, "")}
    rated = {g.casefold(): r for r, names in (prefs.skills or {}).items() for g in names}
    skill_years = {k.casefold(): v for k, v in (getattr(prefs, "skill_years", None) or {}).items()}
    # The person's own answers to questions seen before (question_answers in the preferences): a phrase
    # of the question -> the answer (26 Dec 2026). Longest phrase first, so the most specific wins.
    own = {k.casefold(): v for k, v in (getattr(prefs, "question_answers", None) or {}).items() if v not in (None, "")}
    for key in sorted(own, key=len, reverse=True):
        if key in q.casefold():
            return _pick(str(own[key]), options) if options else str(own[key])
    homes = [a.city.casefold() for a in getattr(getattr(prefs, "location", None), "near_home", [])]
    names = [w for h in homes for w in CITY_WORDS.get(h, (h,))]
    if (m := LIVES_IN.search(q)) and names:
        if any(w in m[1].casefold() for w in names):
            return _pick("Yes", options) if options else "Yes"
        return None
    if WHERE_Q.search(q) and options and names:
        hit = next((o for o in options if any(w in o.casefold() for w in names)), None)
        if hit:
            return hit
    for pat, key in SIMPLE:
        if pat.search(q):
            return _pick(sa.get(key), options) if sa.get(key) else None
    if YEARS_Q.search(q):
        m = TOPIC.search(q)
        topic = m.group(1) if m else ""
        if not topic or TOTAL.search(q) and not re.search(r"experience (?:do you have )?in\b", q, re.I):
            yrs = _years(sa.get("total_experience"))
        elif re.fullmatch(r"(?:total|overall|it|software|the industry|industry)( experience)?", topic.strip(" ?").casefold()):
            yrs = _years(sa.get("total_experience"))
        else:
            yrs, _ = _skill(topic, skill_years, rated)   # only years the person wrote down
        return None if yrs is None else _years_answer(yrs, options)
    if YES_NO_Q.search(q) and (m := TOPIC.search(q)) and re.search(r"\bexperience|worked|work(?:ing)? (?:on|with)|hands[- ]on|knowledge", q, re.I):
        if re.search(r",| and | or |/", m.group(1)):      # "products in Mining, Industrial Automation, ..."
            return None
        yrs, rating = _skill(m.group(1), skill_years, rated)
        if rating is not None and rating >= 3 or yrs:
            return _pick("Yes", options)
    return None


def _years_answer(yrs: float, options: list[str]) -> str | None:
    if not options:
        return str(int(yrs)) if yrs == int(yrs) else str(yrs)
    for o in options:
        lo = o.casefold()
        if yrs == 0 and re.search(r"no experience|^0\b|none|fresher", lo):
            return o
        nums = [float(n) for n in re.findall(r"\d+(?:\.\d+)?", lo)]
        if len(nums) == 2 and nums[0] <= yrs < nums[1]:
            return o
        if len(nums) == 1 and (lo.startswith(("<", "less", "under", "below", "up to")) and yrs < nums[0]
                               or (lo.startswith((">", "more", "over", "above")) or "+" in lo) and yrs > nums[0]
                               or lo.strip(" years") == str(int(nums[0])) and yrs == nums[0]):
            return o
    return None


def _pick(value: str, options: list[str]) -> str | None:
    if not options:
        return value
    v = value.casefold().strip()
    for o in options:
        if o.casefold().strip() == v or v.startswith(o.casefold().strip()):
            return o
    return None
