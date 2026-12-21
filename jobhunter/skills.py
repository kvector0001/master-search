"""Scoring 3 (18 Dec 2026): what the ad really needs, skill by skill, against what the candidate
can do. Plain rules, no AI (decision D10).

The candidate rates skill groups (config/skill_groups.yaml) from -1 to 5 in their preferences
(`skills:`). For each group the ad names, the rules note how firmly it is asked for:
  title or "must / required / mandatory / essential / proven / strong experience in" -> firm, 3
  under a requirements heading, or in the duties                                   -> 2
  "nice to have / preferred / a plus / exposure to / good understanding of"        -> 1
"Java or .NET" is met by Java: a group named as an alternative to one the person rates 3 or more
does not count. Groups the person has not rated are ignored (unknown is not the same as absent).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

import yaml

from .cvmatch import plain_text

GROUPS_FILE = Path(__file__).resolve().parent.parent / "config" / "skill_groups.yaml"
FIRM, MAIN, NICE = 3, 2, 1
# rating -> how well he meets an ask for it. 21 Dec 2026: a skill he has (3+) meets it in full, so
# an ad whose every ask he has scores the whole skills part; 2 and 1 still count as weak.
FIT = {5: 1.0, 4: 1.0, 3: 1.0, 2: 0.4, 1: 0.2}
MIN_FULL_AD = 600          # characters of ad text below which text-based drops are not made

MUST_CUE = re.compile(
    r"\bmust\b|\bmandatory\b|\brequired\b|\bessential\b|\bminimum\b|\bproven\b|"
    r"\b(?:strong|solid|extensive|deep|expert|significant)\s+(?:hands-on\s+)?(?:experience|expertise|"
    r"proficiency|knowledge|background|skills?)\b|\bexpert(?:ise)?\s+in\b|\bproficien(?:t|cy)\s+(?:in|with)\b|"
    r"\bhands-on\s+(?:experience|expertise)\b|\b\d{1,2}\+?\s*(?:years|yrs)\b", re.I)
NICE_CUE = re.compile(
    r"nice[- ]to[- ]have|good[- ]to[- ]have|\bpreferred\b|\bpreferably\b|\ba plus\b|\bis a plus\b|\bplus point\b|"
    r"\bbonus\b|\bdesirable\b|\badvantage(?:ous)?\b|\bideally\b|\bexposure\b|\bfamiliar(?:ity)?\b|"
    r"\bgood understanding\b|\bbasic (?:knowledge|understanding)\b|\bawareness\b|\bwould be great\b|"
    r"\bnot required\b|\boptional\b", re.I)
# "Angular (primary)", "Java / J2EE (mandatory)": a must even inside a long run-on ad (21 Dec 2026).
LOCAL_MUST = re.compile(r"^[^.;,()]{0,25}\(\s*(?:mandatory|primary|must(?:[- ]have)?|required|essential)\s*\)", re.I)
TAG_LINE = re.compile(r"(?:key\s*)?skills?\s*:", re.I)   # "Skills: agile, aws, ..." from the board
LONG_SENTENCE = 45   # a run-on block this long: a "must" in it says little about any one skill
HEADINGS = [  # (pattern at the start of a line or before ":", section weight, firm)
    (r"must[- ]have(?: skills)?|mandatory(?: skills)?|required (?:skills|qualifications|experience)|"
     r"essential (?:skills|requirements)|basic qualifications|minimum qualifications", FIRM, True),
    (r"good[- ]to[- ]have(?: skills)?|nice[- ]to[- ]have(?: skills)?|preferred (?:skills|qualifications|experience)|"
     r"desired skills|bonus points|additional skills", NICE, False),
    (r"requirements|qualifications|what you(?:'|’)?ll need|what you need|what we(?:'|’)?re looking for|"
     r"what we are looking for|skills (?:and|&) experience|key skills|experience/skills required|"
     r"candidate requirement|who you are|you have|you bring", FIRM, False),
    (r"(?:key )?responsibilities|roles? (?:and|&) responsibilities|what you(?:'|’)?ll do|what you will do|"
     r"duties|about (?:us|the company|the role|the team)|job (?:summary|purpose|description)|benefits|perks",
     MAIN, False),
]


@dataclass
class Group:
    name: str
    kind: str
    pattern: re.Pattern
    not_after: re.Pattern | None = None    # a hit right after this does not count ("AI/Machine Learning")


@lru_cache(maxsize=None)
def groups(path: str = str(GROUPS_FILE)) -> dict[str, Group]:
    raw = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    out = {}
    for name, spec in raw.items():
        parts = []
        for w in spec.get("words", []):
            w = str(w)
            if w.startswith("="):
                parts.append(rf"(?-i:{_phrase(w[1:])})")
            else:
                parts.append(_phrase(w))
        after = spec.get("not_after") or []
        out[name.casefold()] = Group(name, spec.get("kind", "skill"),
                                     re.compile(r"(?<![\w+#.])(?:" + "|".join(parts) + r")s?(?![\w+#])", re.I),
                                     re.compile(r"(?:" + "|".join(re.escape(a) for a in after) + r")\s*$", re.I)
                                     if after else None)
    return out


def _phrase(w: str) -> str:
    # Any run of spaces or hyphens between words; "C++" and ".NET" keep their symbols.
    return r"[\s-]+".join(re.escape(p) for p in re.split(r"[\s-]+", w.strip()))


@dataclass
class Asked:
    weight: int = 0        # strongest way the ad asks for it: 3, 2 or 1
    firm: bool = False     # in the title or stated as a must
    in_title: bool = False
    lines: int = 0         # how many sentences name it (alternatives to a skill he has excluded)


@dataclass
class Analysis:
    asked: dict[str, Asked] = field(default_factory=dict)     # group -> how the ad asks for it
    share: float | None = None     # 0-1: how well the person meets what the ad asks
    relevant: int = 0              # distinct groups rated 3+ that the ad names (not "practice" ones)
    matches: list[str] = field(default_factory=list)   # his strong skills the ad asks for
    gaps: list[str] = field(default_factory=list)      # asked firmly, rated 1 or 2
    cap: int | None = None         # most the score may be
    drop: str = ""                 # a -1 skill at the heart of the job
    minus: list[tuple[str, int]] = field(default_factory=list)   # (-1 skill, points)


def sentences(text: str) -> list[tuple[str, int, bool]]:
    """(sentence, section weight, section firm) in order. Headings set the section."""
    text = plain_text(text)
    out, weight, firm = [], MAIN, False
    heads = "|".join(f"(?:{h})" for h, _, _ in HEADINGS)
    for line in re.split(r"\n+|(?<=[.;!?])\s+|\s[•▪●·]\s|•", text):
        line = line.strip(" \t-–*:")
        if not line:
            continue
        # A heading at the start of the line, or any "Heading:" inside it, starts a section.
        pieces = re.split(rf"((?:^|(?<=\s))(?:{heads})\s*:)", line, flags=re.I)
        if len(pieces) == 1:
            m = re.match(rf"(?:{heads})\b", line, re.I)
            if m and len(line.split()) <= 6:
                weight, firm = _section(m[0])
                continue
        for piece in pieces:
            piece = piece.strip()
            if not piece:
                continue
            if re.fullmatch(rf"(?:{heads})\s*:", piece, re.I):
                weight, firm = _section(piece.rstrip(": "))
                continue
            out.append((piece, weight, firm))
    return out


def _section(heading: str) -> tuple[int, bool]:
    for pattern, weight, firm in HEADINGS:
        if re.fullmatch(pattern, heading.strip(), re.I):
            return weight, firm
    return MAIN, False


def ask_map(title: str, text: str, rated: dict[str, int]) -> dict[str, Asked]:
    gs = groups()
    asked: dict[str, Asked] = {}
    strong = [gs[n] for n, r in rated.items() if r >= 3 and n in gs]
    for sentence, sec_weight, sec_firm in sentences(text):
        if TAG_LINE.match(sentence):
            weight, firm = NICE, False      # a board's keyword tags, not what the job requires
        elif NICE_CUE.search(sentence):
            weight, firm = NICE, False
        elif MUST_CUE.search(sentence) and len(sentence.split()) <= LONG_SENTENCE:
            weight, firm = FIRM, True
        else:
            weight, firm = sec_weight, sec_firm
        for name, g in gs.items():
            hits = [h for h in g.pattern.finditer(sentence)
                    if not (g.not_after and g.not_after.search(sentence[:h.start()]))]
            if not hits:
                continue
            if rated.get(name, 3) < 3 and all(_alternative(sentence, h, strong, g) for h in hits):
                continue        # "Java or .NET": met by the skill he has
            w, f = weight, firm
            if any(LOCAL_MUST.match(sentence[h.end():]) for h in hits):
                w, f = FIRM, True
            elif TAG_LINE.match(sentence) and rated.get(name, 3) < 0:
                w = MAIN        # a skill he cannot do in the board's tags: a main ask, not a plus
            a = asked.setdefault(name, Asked())
            a.lines += 1
            a.weight = max(a.weight, w)
            a.firm = a.firm or f
    for name, g in gs.items():
        if g.pattern.search(title or ""):
            a = asked.setdefault(name, Asked())
            a.weight, a.firm, a.in_title = FIRM, True, True
            a.lines += 1
    return asked


def _alternative(sentence: str, hit: re.Match, strong: list[Group], own: Group) -> bool:
    """True when the hit is joined by "or" / "/" to a group the person rates 3 or more."""
    before, after = sentence[:hit.start()], sentence[hit.end():]
    for g in strong:
        if g is own:
            continue
        if re.search(rf"(?:{g.pattern.pattern})\s*(?:/|\bor\b|\band/or\b|,\s*or\b)\s*$", before, re.I) or \
                re.match(rf"^\s*(?:/|\bor\b|\band/or\b)\s*(?:{g.pattern.pattern})", after, re.I):
            return True
    return False


def analyse(title: str, text: str, rated: dict[str, int]) -> Analysis:
    """Skills fit of one ad. `rated`: group name (lower case) -> -1..5."""
    gs = groups()
    an = Analysis(asked=ask_map(title, text, rated))
    total = got = 0.0
    for name, a in sorted(an.asked.items(), key=lambda kv: (-kv[1].weight, kv[0])):
        r = rated.get(name)
        if r is None:
            continue
        label = gs[name].name
        if r < 0:
            kind = gs[name].kind
            heart = a.in_title or (a.firm if kind != "duty" else False) or \
                (a.lines >= (3 if kind != "duty" else 4) and a.weight >= MAIN)
            if heart and not an.drop:
                an.drop = f"needs {label}" + (" (in the title)" if a.in_title else "")
            elif (a.weight >= MAIN if kind != "duty" else a.firm):
                an.minus.append((f"asks {label}, which he does not do", -10))
            continue
        total += a.weight
        got += a.weight * FIT[r]
        if r >= 3:
            # Leadership practices (agile, stakeholders...) fit almost any job: they count in the
            # skills share but not towards the 3 of his skills an ad must name (21 Dec 2026).
            an.relevant += gs[name].kind != "practice"
            if a.weight >= MAIN:
                an.matches.append(label)
        elif a.firm:
            an.gaps.append(label)
            an.cap = min(an.cap or 100, 59 if r <= 1 else 69)
    an.share = got / total if total else None
    if sum(p for _, p in an.minus) < -20:      # several -1 asks: at most -20 together
        an.minus = an.minus[:2]
    return an


# ---------- whole-ad tests ----------

NON_SOFTWARE = re.compile(
    r"mechanical|\bCAD\b|\bCAE\b|solidworks|gd&t|tolerance analysis|\bDFM\b|civil engineering|structural design|"
    r"structural analys\w*|\bFPSO\b|\bFLNG\b|topsides|\bEPC\b|\bFEED\b|piping|\bHAZOP\b|\bHAZID\b|capex projects?|"
    r"chemical process\w*|process safety|power systems|transmission (?:&|and) distribution|\bT&D\b|grid moderni\w+|"
    r"substations?|\bOFGEM\b|hull|naval|fabrication|commissioning|truck bodies|commercial vehicles?|"
    r"manufacturability|plant expansion|powder blending|\bHVAC\b|\bMEP\b|steel structures?|"
    r"\bRTL\b|\bGDS\b|chip design|\bVLSI\b|analog design|wastewater|water treatment|desalination|sludge|"
    r"reverse osmosis|treatment plants?|process engineering|hydraulics?|geotechnical|\brail(?:way)?s?\b|signalling|"
    r"oil (?:and|&) gas|refiner(?:y|ies)|petrochemical|\bGMP\b|aerospace|aircraft|avionics|\bCNC\b|machining|"
    r"welding|foundry|injection mou?lding|\bPLC\b|\bSCADA\b|turbines?|boilers?|power plants?|wind farms?", re.I)
SOFTWARE = re.compile(
    r"software|\bjava\b|spring|micro-?services|\bapis?\b|kubernetes|docker|\breact\b|javascript|typescript|"
    r"node\.?js|python|\bsql\b|ci/cd|devops|\bsaas\b|backend|back-end|front-?end|full[- ]stack|\bcode\b|coding|"
    r"scrum|sprints?|web services|distributed systems|\bgit\b|jenkins|\bcloud\b|agile", re.I)
SUPPORT = re.compile(
    r"production support|application support|prod support|\bL[123]\b|level ?[123] support|24 ?[x/] ?7|"
    r"support rosters?|on-?call|incident management|problem management|service requests?|\bITIL\b|\bITSM\b|"
    r"run the bank|\bBAU\b|service delivery|sustenance|runbooks?|standard operating procedures|\bSOPs?\b|"
    r"hypercare|ticketing|tickets|\bSLAs?\b|root[- ]cause|\bRCA\b|shift (?:support|roster)|(?-i:\bRUN\b)|"
    r"run operations|operational support|production stability|incident response|major[- ]incidents?|"
    r"exception handling|production defects|escalations|service resilience|service health|operational continuity|"
    r"platform support|monitoring", re.I)
PROGRAMME = re.compile(
    r"program(?:me)? management|\bPMO\b|program(?:me)? governance|\bRAID\b|status reports?|status reporting|"
    r"steering committees?|milestones?|project plans?|project planning|portfolio management|"
    r"program(?:me)? managers?|project management|project managers?|stage gates?|project tracking|"
    r"delivery governance|governance forums?", re.I)
BUILD = re.compile(
    r"design\w*|develop\w*|architect\w*|\bbuild\w*|\bcode\b|coding|engineer\w*|implement\w*|micro-?services|"
    r"\bjava\b|spring|\bapis?\b|cloud|kubernetes|moderni[sz]\w*|platform\w*", re.I)


def _distinct(pattern: re.Pattern, text: str) -> set[str]:
    return {re.sub(r"[\s-]+", " ", m.lower()) for m in pattern.findall(text)}


def wrong_kind(title: str, text: str) -> str:
    """Why the job is not a software leadership job at all, or ''."""
    t = plain_text(text)
    non, sw = _distinct(NON_SOFTWARE, t), _distinct(SOFTWARE, t)
    if len(non) >= 4 and len(non) > len(sw):
        return "not a software job (" + ", ".join(sorted(non)[:4]) + ")"
    build = len(BUILD.findall(t))
    for kind, pattern in (("support", SUPPORT), ("programme management", PROGRAMME)):
        found = _distinct(pattern, t)
        if len(found) >= 5 or (len(found) >= 3 and build < 4 * len(found)):
            return f"mostly {kind} work (" + ", ".join(sorted(found)[:4]) + ")"
    return ""


# ---------- leadership, level, hands-on ----------

PEOPLE = re.compile(
    r"people manage\w*|people leader\w*|line manage\w*|direct reports?|manag\w+ (?:a |the |an? )?(?:\w+ ){0,2}teams?|"
    r"lead(?:ing)? (?:a |the )?(?:\w+ ){0,2}teams?|team of \d+|build(?:ing)? (?:and \w+ )?(?:high[- ]performing )?teams?|"
    r"hiring|recruit\w*|mentor\w*|coach\w*|performance (?:management|reviews?)|career (?:development|growth)|"
    r"1:1s?|one-on-ones?|grow(?:ing)? the team|develop(?:ing)? talent|succession planning|engineering leadership|"
    r"engineering managers?", re.I)
OWNERSHIP = re.compile(r"\bown(?:s|ing|ership)?\b|accountab\w+|strateg\w+|roadmaps?|stakeholders?|cross-functional|"
                       r"decision[- ]making|drive (?:the )?(?:vision|direction)", re.I)
HANDS_ON = re.compile(r"(\d{2})\s?%\s*(?:of (?:the |your )?time\s*)?(?:hands[- ]on|coding|technical work|"
                      r"individual contribut\w+)|hands[- ]on[^.%]{0,20}?(\d{2})\s?%", re.I)
IC_ROLE = re.compile(r"individual contributor (?:role|position)|as an individual contributor|\bIC role\b", re.I)


def leadership_fit(text: str) -> tuple[float, str]:
    t = plain_text(text)
    people = _distinct(PEOPLE, t)
    own = _distinct(OWNERSHIP, t)
    fit = min(1.0, 0.3 + 0.175 * len(people) + 0.05 * min(len(own), 4))
    return fit, f"{len(people)} people-leadership signs"


def people_signs(text: str) -> int:
    """How many different people-leadership signs the ad has (manage a team, hiring, mentoring...)."""
    return len(_distinct(PEOPLE, plain_text(text)))


def hands_on_minus(text: str) -> tuple[str, int] | None:
    t = plain_text(text)
    shares = [int(a or b) for a, b in HANDS_ON.findall(t)]
    share = max(shares, default=0)
    if share > 60 or IC_ROLE.search(t):
        return (f"hands-on {share}% of the time" if share > 60 else "individual-contributor role"), -10
    if share >= 30:
        return f"hands-on {share}% of the time", -5
    return None


LEVELS = [  # (title words, label, fit) first match wins
    (r"senior director|\bsvp\b|senior vice president|\bevp\b|chief|\bcto\b", "stretch", 0.85),
    (r"\bdirector\b|\bhead\b|\bvp\b|vice president(?! -? ?technology program)", "next step", 1.0),
    (r"principal engineering manager|senior engineering manager|senior manager|\bsr\.? manager|\bavp\b|"
     r"assistant vice president|associate director", "same level", 0.9),
    (r"\bmanager\b", "same level", 0.85),
    (r"principal|architect|staff", "sideways (architect / principal)", 0.8),
    (r"\blead\b", "step down", 0.7),
]


def level_fit(title: str) -> tuple[float, str]:
    for pattern, label, fit in LEVELS:
        if re.search(pattern, title or "", re.I):
            # "Assistant Vice President" holds "vice president": the more junior rule is above it.
            if label == "next step" and re.search(r"assistant vice president|\bavp\b", title, re.I):
                return 0.9, "same level"
            return fit, label
    return 0.75, "level unclear"


# ---------- CVs ----------

def cv_coverage(asked: dict[str, Asked], rated: dict[str, int], cv_text: str) -> tuple[list[str], list[str]]:
    """(skills asked that the CV shows, skills he has but the CV does not show), for groups he rates
    3+ that the ad asks for in its main text."""
    gs = groups()
    shown, missing = [], []
    for name, a in asked.items():
        if rated.get(name, 0) >= 3 and a.weight >= MAIN:
            (shown if gs[name].pattern.search(cv_text or "") else missing).append(gs[name].name)
    return shown, missing
