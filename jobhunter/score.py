"""Filter and score a job with plain rules; no AI. Every point is explained in `reason`.

Two scorings; settings `scoring_version` picks one.
  1 (Dec 2026): title 40 + skills 25 + experience 15 + location 10 + good_to_have points, cap 100.
  2 (17 Dec 2026): hard filters first, then a weighted sum of four parts, each graded 0-1:
     role fit 35, preference fit 30, CV match 20, experience fit 15; minus penalties.
     (Multi-attribute scoring: weights set by the candidate's ranking of the parts.)
  3 (18 Dec 2026, "skills first"; used for candidates with a `skills:` list, else 2):
     skills 40 + leadership 20 + experience and level 15 + domain 10 + preferences 10 + title 5,
     plus the employer-tier bonus, minus penalties, then caps. See skills.py.
"""
from __future__ import annotations

import csv
import re
from dataclasses import dataclass, field
from pathlib import Path

from . import cvmatch, rules, skills
from .collectors.ats import Job
from .config import Preferences

TITLE, SKILLS, EXPERIENCE, LOCATION = 40, 25, 15, 10
SKILLS_FOR_FULL_MARKS = 6

# Scoring 2. Weights in the order Vector ranked them for both candidates, 17 Dec 2026.
WEIGHTS = {"role": 35, "preference": 30, "cv": 20, "experience": 15}
# Scoring 3 (18 Dec 2026): what he can do leads, the title counts little.
# 21 Dec 2026 (user): skills 60 (fit 48 + depth 12), leadership and level 15, domain 15, place 10.
# Years, title, individual-contributor work and step-down titles are filters, not points.
WEIGHTS3 = {"skills": 48, "depth": 12, "leadership": 15, "domain": 15, "preference": 10}
DEPTH_FULL = 5      # core skills (rated 4-5) asked as main asks for the full depth points
SENIOR_IC_TITLE = re.compile(r"principal|architect|\bstaff\b|distinguished|fellow", re.I)
OTHER_TITLE = 0.7          # role fit of a wanted title that is not in match.top_titles
PLACE_POINTS = 10          # the place's share of preference fit, in good_to_have points
PLACE_GRADE = {"remote": 1.0, "check location": 0.5}   # "<city> near home" 1.0, "<city>" 0.8
TIER_RULES = {"gulf_hq_employer", "india_china_russia_revenue"}   # one employer, one tier
LANGUAGES = ["English", "Hindi", "Arabic", "French", "German", "Spanish", "Portuguese", "Italian",
             "Dutch", "Russian", "Turkish", "Mandarin", "Cantonese", "Chinese", "Japanese",
             "Korean", "Urdu", "Bengali", "Gujarati", "Kannada", "Malayalam", "Marathi",
             "Punjabi", "Tamil", "Telugu", "Hebrew", "Polish", "Thai", "Vietnamese", "Bahasa"]
# "native" / "speak" alone are not demands ("Native Spanish speakers welcome"); "must speak" still is.
UNREAD_MAX = 59     # an unread ad can be "possible", never "best" (18 Dec 2026)
REQUIRED = r"fluen|proficien|bilingual|mandatory|must|require|essential|command of"
OPTIONAL = r"preferred|a plus|advantage|nice to have|desirable|bonus|good to have|beneficial|optional"


@dataclass
class Verdict:
    score: int = 0
    reason: str = ""
    dropped: str = ""  # why a must-have failed; blank when the job is kept
    location_bucket: str = ""
    cv_variant: str = ""
    employer_tier: int | str = ""
    matched: list[str] = field(default_factory=list)
    cv_match: str = ""      # "Leader Head Engineering 64% · Principal AI 48%"
    cv_missing: str = ""    # key terms of the ad that the chosen CV lacks
    cv_has: str = ""        # the ad's most telling terms that the chosen CV has
    cv_share: float | None = None   # best CV match, 0-1; None when not measured
    top_title: bool = False         # the title is one of match.top_titles (or there are none)
    penalties: list[str] = field(default_factory=list)
    # Scoring 3
    skills: str = ""        # "78%": how well he meets what the ad asks
    matches: str = ""       # his strong skills the ad asks for
    gaps: str = ""          # must-haves he rates 1-2, and -1 skills asked
    level: str = ""         # "next step", "same level", ...
    capped: bool = False    # a must-have he lacks held the score down


def years_asked(text: str) -> tuple[int, int | None] | None:
    """(minimum, maximum or None) of the largest experience demand in the ad.

    The largest is used because ads list the total first and then parts of it:
    "12+ years in engineering, 3+ years leading teams". Years under a "preferred" or "nice to
    have" heading count only when the ad states no other demand ("Minimum 8+ years ...
    Preferred: 10+ years" asks 8).
    """
    text = cvmatch.plain_text(text)
    found, wished = [], []
    pattern = (r"(?<![\d.])(\d{1,2})\s*(?:\+|plus)?\s*(?:(?:-|–|—|to)\s*(\d{1,2})\s*\+?)?\s*"
               r"(?:years?|yrs?)\b")
    for m in re.finditer(pattern, text, re.I):
        near = text[max(0, m.start() - 60):m.end() + 90]
        low, high = int(m[1]), int(m[2]) if m[2] else None
        if re.search(r"experience|exp\b", near, re.I) and 0 < low <= 30:
            if high is None or low <= high:
                (wished if _under_preferred(text, m.start()) else found).append((low, high))
    found = found or wished
    return max(found, key=lambda f: f[0]) if found else None


def experience_text(job: Job) -> str:
    """What the ad asks, for the one-line summary on the page: "12-18 yrs", "15+ yrs" or ""."""
    years = years_asked(job.description) or years_asked(job.experience)
    if not years:
        return ""
    return f"{years[0]}-{years[1]} yrs" if years[1] else f"{years[0]}+ yrs"


def _under_preferred(text: str, at: int) -> bool:
    """True when the nearest heading-like word before `at` is "preferred", not "required"."""
    before = text[max(0, at - 400):at].lower()
    wish = [m.end() for m in re.finditer(OPTIONAL, before)]
    need = [m.end() for m in re.finditer(r"minimum|required|requirement|must|basic qualif|"
                                         r"what you need|you have|you bring|you will need", before)]
    return bool(wish) and (not need or wish[-1] > need[-1])


def other_language(text: str, accepted: list[str]) -> str | None:
    """A language the ad requires that is not accepted."""
    ok = {a.casefold() for a in accepted}
    letters = re.findall(r"[^\W\d_]", text)
    # Devanagari (Hindi) letters count as accepted script when Hindi is accepted.
    odd = sum(not c.isascii() and not ("hindi" in ok and "\u0900" <= c <= "\u097f") for c in letters)
    if letters and odd > 0.3 * len(letters):
        return "ad not in English"
    for sentence in re.split(r"[.\n;•]", text):
        if not re.search(REQUIRED, sentence, re.I):
            continue
        # "English and German required, French preferred": judge each clause on its own.
        clauses = re.split(r",|\bbut\b|\bwhile\b", sentence) if re.search(OPTIONAL, sentence, re.I) else [sentence]
        for clause in clauses:
            if not re.search(REQUIRED, clause, re.I) or re.search(OPTIONAL, clause, re.I):
                continue
            for name in LANGUAGES:
                if name.casefold() in ok:
                    continue
                # Any case ("must speak german"), but lower-case "polish"/"thai" only next to a language word.
                if re.search(rf"\b{name}\b", clause) or (
                        re.search(rf"\b{name}\b", clause, re.I)
                        and re.search(r"speak|fluen|language|native|written|spoken|proficien", clause, re.I)):
                    return name
    return None


def keywords_in(text: str, keywords: list[str]) -> list[str]:
    # A plural is allowed ("data engineers"), except after a preposition phrase: "on contract" must
    # not match "hold the line on contracts".
    def plural(k):
        return "" if re.match(r"(?:on|as|in|at|for|by)\s", k, re.I) else "s?"
    return [k for k in keywords
            if re.search(rf"(?<!\w){re.escape(k)}{plural(k)}(?!\w)", text, re.I)]


def tier_of(job: Job, prefs: Preferences) -> int | str:
    """From the employer's country. For `markets` tiers that is a stand-in for revenue."""
    for t in sorted(prefs.companies.preference_tiers, key=lambda t: t.tier):
        places = t.countries + t.markets
        if not places or job.company_country.casefold() in {p.casefold() for p in places}:
            return t.tier
    return ""


def _tier_rule(kind: str):
    def check(job, prefs, text, bucket, points):
        tier = tier_of(job, prefs)
        return points if any(t.tier == tier and getattr(t, kind)
                             for t in prefs.companies.preference_tiers) else 0
    return check


def _domain(job, prefs, text, bucket, points):
    return min(points, 2 * len(keywords_in(text, prefs.boost_keywords)))


FX: dict[str, float] = {}     # rupees per unit, set by the collect run from settings.fx_rates_to_inr


def stated_pay_lpa(text: str) -> float | None:
    """The top of the pay the ad states, in INR lakhs per year, if any. Same reader as the page
    (extract.pay: needs pay wording, so "30 lakh users" is not pay; knows crores). Foreign pay is
    converted with FX (18 Dec 2026: pay is a strict filter in any currency)."""
    from .extract import pay
    p = pay(text or "", FX)
    return round(p.high_lpa, 1) if p else None


def _salary(job, prefs, text, bucket, points):
    wanted, pay = prefs.compensation.min_ctc_inr_lpa, stated_pay_lpa(text)
    if not wanted or pay is None:
        return None         # not stated: scoring 2 gives half
    return points if pay >= wanted else 0


# good_to_have ids the tool can check. `check` warns about any id that is not here.
def big_employers() -> list[str]:
    """Shared list of large, stable employers (config/big_employers.csv), for the big_employer bonus."""
    global _BIG
    if _BIG is None:
        path = Path(__file__).resolve().parent.parent / "config" / "big_employers.csv"
        rows = csv.DictReader(path.open(encoding="utf-8-sig")) if path.is_file() else []
        _BIG = [r["company"].strip() for r in rows if (r.get("company") or "").strip()]
    return _BIG


_BIG: list[str] | None = None


def _big_employer(job, prefs, text, bucket, points):
    # "Amazon" matches "Amazon Development Centre India"; whole words only.
    return points if keywords_in(job.company, big_employers()) else 0


GOOD_TO_HAVE = {
    "big_employer": _big_employer,
    "gulf_hq_employer": _tier_rule("countries"),
    "india_china_russia_revenue": _tier_rule("markets"),
    "fully_remote": lambda job, prefs, text, bucket, points: points if bucket == "remote" else 0,
    "domain_match": _domain,
    "salary_meets_min": _salary,
}
MUST_HAVE = {"location", "role", "seniority", "language", "not_excluded", "no_dealbreaker",
             "core_skills", "min_salary", "skills_fit"}


def unknown_rules(prefs: Preferences) -> list[str]:
    return [r.id for r in prefs.must_have if r.id not in MUST_HAVE] + \
           [r.id for r in prefs.good_to_have if r.id not in GOOD_TO_HAVE] + \
           [f"skills: {n}" for n in prefs.rated() if n not in skills.groups()]


def quick_check(job: Job, prefs: Preferences) -> Verdict:
    """Rules that need only the title, employer and location, so run before opening the ad."""
    must = {r.id for r in prefs.must_have}
    v = Verdict(location_bucket=rules.location_bucket(job, prefs) or "",
                employer_tier=tier_of(job, prefs))
    role = rules.match_role(job.title, prefs)
    if role:
        v.cv_variant = prefs.roles[role[0]].cv
    if "location" in must and not v.location_bucket:
        v.dropped = "location"
    elif "not_excluded" in must and rules.excluded(job, prefs):
        v.dropped = "excluded employer"
    elif "role" in must and not role:
        v.dropped = "title not in your roles"
    elif "no_dealbreaker" in must and (hit := _dealbreaker(job.title, "", prefs)):
        v.dropped = f"dealbreaker: {hit}"
    return v


def full_check(job: Job, prefs: Preferences, cvs: dict | None = None,
               version: int = 1) -> Verdict:
    """Hard rules, then the score. `cvs`: {cv path: its terms}, for scoring 2's CV match."""
    v = quick_check(job, prefs)
    if v.dropped:
        return v
    must = {r.id for r in prefs.must_have}
    text = f"{job.title}\n{job.description}"
    years = years_asked(job.description) or years_asked(job.experience)
    low, high = prefs.seniority.min_years_required, prefs.seniority.max_years_required
    if "seniority" in must and years:
        asked = f"{years[0]}-{years[1]}" if years[1] else f"{years[0]}+"
        floor = low if years[1] else (prefs.seniority.min_years_open_ended or low)
        lower_floor = prefs.seniority.min_years_lower_end
        if (years[1] or years[0]) < floor or years[0] > high or (lower_floor and years[0] < lower_floor):
            v.dropped = f"asks {asked} years, you want {low}-{high}"
            return v
    wanted = prefs.compensation.min_ctc_inr_lpa
    if "min_salary" in must and wanted and (pay := stated_pay_lpa(text)) is not None and pay < wanted:
        v.dropped = f"pay {pay:g} LPA, below the minimum {wanted:g}"
        return v
    if "language" in must and (name := other_language(job.description, prefs.languages)):
        v.dropped = f"language: {name}"
        return v
    if "no_dealbreaker" in must and (hit := _dealbreaker(job.title, job.description, prefs)):
        v.dropped = f"dealbreaker: {hit}"
        return v
    # Needs the ad text; an unread ad is kept and marked AD TEXT NOT READ instead.
    v3 = version >= 3 and bool(prefs.skills)
    if v3:
        return _check_v3(job, prefs, v, years, text, cvs or {})
    if "core_skills" in must and job.description and (core := prefs.match.core_skills):
        missing = [name for name, words in (("domain", core.domain), ("craft", core.craft))
                   if words and not keywords_in(text, words)]
        if missing:
            v.dropped = f"core skills: no {' or '.join(missing)} word in the ad"
            return v

    parts = _parts_v2(job, prefs, v, years, text, cvs or {}) if version >= 2 else \
        _parts_v1(job, prefs, v, years, text)
    # Unread ad: the link's words ("...-engineering-manager-net-azure") are all there is to go on.
    ad = job.description or " ".join(re.findall(r"[A-Za-z]+", job.url.rsplit("/", 2)[-2] + " " +
                                                job.url.rsplit("/", 1)[-1]))
    for pen in prefs.match.penalties:
        if keywords_in(job.title, pen.title_has) or keywords_in(ad, pen.text_has):
            parts.append((f"penalty: {pen.name}", pen.points))
            v.penalties.append(pen.name)
    v.score = max(0, min(100, sum(p for _, p in parts)))
    if not job.description and v.score > UNREAD_MAX:
        # Without the ad, skills, years and pay are guesses: never rank it above ads that were read.
        parts.append((f"ad not read, capped at {UNREAD_MAX}", UNREAD_MAX - v.score))
        v.score = UNREAD_MAX
    v.reason = "; ".join(f"{label} {points:+d}" for label, points in parts)
    if not job.description:
        v.reason += "; AD TEXT NOT READ"
    return v


def _parts_v1(job, prefs, v, years, text) -> list[tuple[str, int]]:
    skills = keywords_in(text, prefs.boost_keywords)
    parts = [(f"title fits '{role[1]}'" if (role := rules.match_role(job.title, prefs))
              else "title differs", TITLE if role else 0),
             (f"skills: {', '.join(skills[:6])}" if skills else "no listed skills found",
              round(SKILLS * min(len(skills), SKILLS_FOR_FULL_MARKS) / SKILLS_FOR_FULL_MARKS)),
             (f"asks {years[0]}{f'-{years[1]}' if years[1] else '+'} yrs" if years
              else "experience not stated", EXPERIENCE if years else EXPERIENCE // 2),
             (v.location_bucket, LOCATION // 2 if v.location_bucket == "check location"
              else LOCATION)]
    for rule in prefs.good_to_have:
        check = GOOD_TO_HAVE.get(rule.id)
        if check and (points := check(job, prefs, text, v.location_bucket, rule.points)):
            parts.append((rule.id, points))
            v.matched.append(rule.id)
    return parts


def _parts_v2(job, prefs, v, years, text, cvs) -> list[tuple[str, int]]:
    out = []
    v.top_title = role_fit(job, prefs)[0] == 1.0
    for part, (fit, label) in (("role", role_fit(job, prefs)),
                               ("preference", preference_fit(job, prefs, text, v)),
                               ("cv", cv_fit(job, prefs, v, cvs)),
                               ("experience", experience_fit(years, prefs))):
        out.append((label, round(WEIGHTS[part] * fit)))
    return out


def auto_pick_ok(job: Job, v: Verdict, prefs: Preferences, km: float | None = None) -> str:
    """'' when the job may be auto-picked, else the first rule it fails. Every rule must hold.

    km: road km from home to the job's known place or office, when there is one."""
    rule = prefs.apply.auto_pick
    if v.dropped:
        return "dropped"
    if job.source.lower() not in prefs.apply.auto_apply_on:
        return "not a site the tool applies on"
    if v.location_bucket == "check location" and not _place_ok(job, prefs, km):
        return "place not confirmed"    # P1: never auto-apply where he may have to relocate
    if job.source == "naukri" and job.apply_how == "company site":
        return "applies on the company's site"
    if job.source == "naukri" and job.apply_how == "questions" and getattr(prefs.apply, "answer_questions", "off") != "on":
        # 29 Dec 2026: with the bot answering recruiter questions (D3 revised 23 Dec), question jobs
        # may be picked too; it still stops at a question it cannot answer or skip.
        return "recruiter questions (the bot does not answer them for this person)"
    if not job.description:
        return "full ad not read"
    if v.score < rule.min_score:
        return f"score under {rule.min_score}"
    if not v.top_title:
        return "not a top title"
    if v.penalties:
        return "has minus points"
    if v.capped:
        return "a must-have he lacks"
    if v.cv_share is None or v.cv_share * 100 < rule.min_cv_match:
        # Scoring 3: cv_share is the skills match (how much of what the ad asks he can do).
        return f"{'skills' if v.skills else 'CV'} match under {rule.min_cv_match}%"
    return ""


def _place_ok(job: Job, prefs: Preferences, km: float | None) -> bool:
    """A home-city job with no area named: fine for auto-pick when a known office is within commute
    range, or when the candidate allows the city with no area (apply.auto_pick.city_without_area)."""
    for area in prefs.location.near_home:
        names = rules.CITY_NAMES.get(area.city, [area.city])
        if not rules._mentions(job.location, names) or rules._mentions(job.location, area.reject_areas):
            continue
        if rules._mentions(job.location, rules.INDIAN_CITIES):
            return False                # "Bengaluru / Pune": may be the other city
        if km is not None and area.max_commute_km:
            return km <= area.max_commute_km
        return prefs.apply.auto_pick.city_without_area
    return False


def role_fit(job: Job, prefs: Preferences) -> tuple[float, str]:
    role = rules.match_role(job.title, prefs)
    if not role:
        return 0.0, "role: title differs"
    have = rules.words(job.title)
    top = [t for t in prefs.match.top_titles if rules.words(t) <= have]
    if top or not prefs.match.top_titles:
        return 1.0, f"role: top title '{top[0] if top else role[1]}'"
    return OTHER_TITLE, f"role: wanted title '{role[1]}' (not a top title)"


def preference_fit(job: Job, prefs: Preferences, text: str, v: Verdict) -> tuple[float, str]:
    """Place plus the candidate's good_to_have points, as a share of the most possible."""
    bucket = v.location_bucket
    grade = PLACE_GRADE.get(bucket, 1.0 if bucket.endswith("near home") else 0.8)
    got, best, said = PLACE_POINTS * grade, PLACE_POINTS, [bucket or "place unknown"]
    tiers = [r.points for r in prefs.good_to_have if r.id in TIER_RULES]
    best += max(tiers, default=0)
    for rule in prefs.good_to_have:
        if rule.id not in TIER_RULES:
            best += rule.points
        check = GOOD_TO_HAVE.get(rule.id)
        if not check:
            continue
        points = check(job, prefs, text, bucket, rule.points)
        if points is None:          # e.g. pay not stated: neither good nor bad
            points = rule.points / 2
        elif points:
            v.matched.append(rule.id)
            said.append(rule.id.replace("_", " "))
        got += points
    return got / best, f"preference: {', '.join(said)} ({got:g}/{best})"


def cv_fit(job: Job, prefs: Preferences, v: Verdict, cvs: dict) -> tuple[float, str]:
    """How alike the ad and the best CV are. Sets the CV to send and what it lacks."""
    if not job.description or not cvs:
        return 0.5, "CV match: " + ("ad not read" if cvs else "CV not read")
    # The employer's name and places are frequent in its own ad but say nothing about fit.
    skip = rules.words(job.company) | rules.words(job.location) | \
        {n for names in rules.CITY_NAMES.values() for n in names} | {"india", "remote"}
    core = prefs.match.core_skills
    extra = tuple(prefs.boost_keywords + (core.craft + core.domain if core else []))
    results = {path: m for path, cv in cvs.items()
               if (m := cvmatch.match(job.description, cv, skip, extra))}
    if not results:
        return 0.5, "CV match: ad too short"
    best = max(results, key=lambda cv: results[cv].similarity)
    v.cv_variant = best
    v.cv_match = " · ".join(f"{cvmatch.cv_label(cv)} {m.share:.0%}"
                            for cv, m in sorted(results.items(), key=lambda r: -r[1].similarity))
    v.cv_missing = ", ".join(results[best].missing)
    v.cv_has = ", ".join(results[best].found)
    v.cv_share = results[best].share
    share = results[best].share
    return share, f"CV match {share:.0%} ({cvmatch.cv_label(best)})"


def experience_fit(years: tuple[int, int | None] | None, prefs: Preferences) -> tuple[float, str]:
    """Full marks when the ask suits the candidate's years; less when the job is far more junior."""
    have = prefs.candidate.total_experience_years
    if not years:
        return 0.5, "experience: not stated"
    low, high = years
    asked = f"{low}-{high}" if high else f"{low}+"
    if low > have:
        fit = max(0.0, 1 - (low - have) / 5)
    else:
        gap = have - (high if high else low + 8)   # "10+" suits up to 18 years
        fit = 1.0 if gap <= 0 else max(0.4, 1 - gap / 10)
    return fit, f"experience: asks {asked}, has {have:g}"


def _dealbreaker(title: str, text: str, prefs: Preferences) -> str | None:
    for d in prefs.dealbreakers:
        if keywords_in(title, d.title_has) or keywords_in(text, d.text_has):
            return d.name
    return None


# ---------- scoring 3 ----------

MIN_RELEVANT = 3     # the ad must ask for at least this many skills he rates 3 or more


def _check_v3(job: Job, prefs: Preferences, v: Verdict, years, text: str, cvs: dict) -> Verdict:
    rated = prefs.rated()
    ad = cvmatch.plain_text(job.description or "")
    full = len(ad) >= skills.MIN_FULL_AD
    an = skills.analyse(job.title, ad, rated)
    if full:
        why = skills.wrong_kind(job.title, ad) or an.drop
        if not why and an.relevant < MIN_RELEVANT:
            why = f"asks for only {an.relevant} of his skills"
        if why:
            v.dropped = why
            return v
    elif an.drop and next((a for a in an.asked.values() if a.in_title), None):
        v.dropped = an.drop        # the title alone says it ("Data Engineer")
        return v
    v.top_title = role_fit(job, prefs)[0] == 1.0
    lead, lead_says = skills.leadership_fit(ad) if full else (0.5, "ad not read")
    level, v.level = skills.level_fit(job.title)
    # Filters (21 Dec 2026): a lead-level title, an individual-contributor role, no people leadership.
    if v.level == "step down" and prefs.match.drop_lead_titles:
        v.dropped = "a step down (lead-level title)"
        return v
    hands = skills.hands_on_minus(ad) if full else None
    if hands and hands[1] <= -10:
        v.dropped = hands[0]
        return v
    if full and prefs.match.require_people_leadership and not skills.people_signs(ad) \
            and not SENIOR_IC_TITLE.search(job.title or ""):
        v.dropped = "no people leadership in the ad"
        return v
    years_says = experience_fit(years, prefs)[1]
    share = an.share if (full and an.share is not None) else 0.5
    gs = skills.groups()
    core = [n for n, a in an.asked.items() if rated.get(n, 0) >= 4 and a.weight >= skills.MAIN
            and gs[n].kind != "practice"]
    depth = min(1.0, len(core) / DEPTH_FULL)
    domain = _domain_fit(an, prefs, rated)
    pref, pref_says = preference_fit_v3(job, prefs, text, v)
    parts = [
        (f"skills: meets {share:.0%} of what the ad asks" + (f" ({', '.join(an.matches[:5])})" if an.matches else ""),
         WEIGHTS3["skills"] * share),
        (f"depth: {len(core)} of his core skills asked", WEIGHTS3["depth"] * depth),
        (f"leadership and level: {lead_says}, {v.level} (experience: {years_says})",
         WEIGHTS3["leadership"] * (0.5 * lead + 0.5 * level)),
        (f"domain: {domain[1]}", WEIGHTS3["domain"] * domain[0]),
        (f"preference: {pref_says}", WEIGHTS3["preference"] * pref),
    ]
    parts = [(label, round(points)) for label, points in parts]
    for rule in prefs.good_to_have:        # employer tier: a flat bonus (Gulf HQ +10, 18 Dec 2026)
        if rule.id in TIER_RULES and (got := GOOD_TO_HAVE[rule.id](job, prefs, text, v.location_bucket, rule.points)):
            parts.append((rule.id.replace("_", " "), got))
            v.matched.append(rule.id)
    for label, points in an.minus:
        parts.append((f"penalty: {label}", points))
        v.penalties.append(label)
    if hands:                           # 30-60% hands-on; more than that is dropped above
        parts.append((f"penalty: {hands[0]}", hands[1]))
        v.penalties.append(hands[0])
    url_words = " ".join(re.findall(r"[A-Za-z]+", job.url.rsplit("/", 2)[-2] + " " + job.url.rsplit("/", 1)[-1]))
    for pen in prefs.match.penalties:
        if keywords_in(job.title, pen.title_has) or keywords_in(ad or url_words, pen.text_has):
            parts.append((f"penalty: {pen.name}", pen.points))
            v.penalties.append(pen.name)
    v.score = max(0, min(100, sum(p for _, p in parts)))
    cap = an.cap if full else None
    if cap and v.score > cap:
        parts.append((f"must-have he lacks ({', '.join(an.gaps)}), capped at {cap}", cap - v.score))
        v.score, v.capped = cap, True
    if not full and v.score > UNREAD_MAX:
        parts.append((f"ad not read, capped at {UNREAD_MAX}", UNREAD_MAX - v.score))
        v.score = UNREAD_MAX
    v.reason = "; ".join(f"{label} {points:+d}" for label, points in parts)
    if not job.description:
        v.reason += "; AD TEXT NOT READ"
    elif not full:
        v.reason += "; ONLY PART OF THE AD READ"
    v.skills = f"{share:.0%}" if full and an.share is not None else ""
    v.cv_share = share if full and an.share is not None else None
    v.matches = ", ".join(an.matches)
    v.gaps = ", ".join([f"{g} (must-have)" for g in an.gaps] + [label.removeprefix("asks ").split(",")[0]
                                                             for label, _ in an.minus])
    _cv_v3(v, an, rated, cvs)
    return v


def _domain_fit(an, prefs, rated) -> tuple[float, str]:
    gs = skills.groups()
    best, says = 0.0, "not his field"
    for name in an.asked:
        g = gs.get(name)
        if not g or rated.get(name, 0) < 4 or g.kind not in ("domain", "industry"):
            continue
        fit = 1.0 if g.kind == "domain" else 0.6
        if fit > best:
            best, says = fit, g.name
    return best, says


def preference_fit_v3(job: Job, prefs: Preferences, text: str, v: Verdict) -> tuple[float, str]:
    """Place plus the good_to_have points, except the employer tier (a flat bonus in scoring 3) and
    domain_match (the domain part)."""
    bucket = v.location_bucket
    grade = PLACE_GRADE.get(bucket, 1.0 if bucket.endswith("near home") else 0.8)
    got, best, said = PLACE_POINTS * grade, PLACE_POINTS, [bucket or "place unknown"]
    for rule in prefs.good_to_have:
        if rule.id in TIER_RULES or rule.id == "domain_match" or not (check := GOOD_TO_HAVE.get(rule.id)):
            continue
        best += rule.points
        points = check(job, prefs, text, bucket, rule.points)
        if points is None:
            points = rule.points / 2
        elif points:
            v.matched.append(rule.id)
            said.append(rule.id.replace("_", " "))
        got += points
    return got / best, ", ".join(said)


def _cv_v3(v: Verdict, an, rated: dict, cvs: dict) -> None:
    """The CV that shows most of the skills asked, and what to add to it."""
    if not cvs:
        return
    results = {path: skills.cv_coverage(an.asked, rated, cv.text) for path, cv in cvs.items()}
    if not any(shown or missing for shown, missing in results.values()):
        return
    best = max(results, key=lambda p: len(results[p][0]))
    if len(results[best][0]) > len(results.get(v.cv_variant, ([], []))[0]):
        v.cv_variant = best
    shown, missing = results.get(v.cv_variant, results[best])
    asked = len(shown) + len(missing)
    v.cv_match = " · ".join(f"{cvmatch.cv_label(p)} shows {len(r[0])} of {asked}"
                            for p, r in sorted(results.items(), key=lambda kv: -len(kv[1][0])))
    v.cv_has = ", ".join(shown)
    v.cv_missing = ", ".join(missing)
