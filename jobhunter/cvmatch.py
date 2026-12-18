"""How much of what a job ad asks for appears in a CV. Plain word statistics; no AI.

Method (TF-IDF cosine similarity, the usual baseline for matching CVs to job ads): each text
becomes a list of word weights, where words frequent in that text but rare across all ads weigh
most ("cash management", "Kubernetes") and words every ad uses ("team", "benefits") weigh little.
The similarity of the two lists (0-1) is turned into a 0-100% match with a scale set from real ads.
Tried first (17 Dec 2026) and dropped: share of the ad's top terms found in the CV. Too noisy,
because an ad's rarest words are mostly about the employer, not the skills.
"""
from __future__ import annotations

import html
import math
import re
import zipfile
from collections import Counter
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

# Similarity scale, from 345 (PR) and 163 (Vector) title-matching ads on 17 Dec 2026:
# most ads sit at 0.03-0.05; the best fits reach 0.08-0.11. 100% at FULL, 0% at FLOOR.
SIMILARITY_FLOOR, SIMILARITY_FULL = 0.02, 0.08
KEY_TERMS = 25        # key terms taken from each ad
MISSING_SHOWN = 8
# A word must appear in this many ads (the ad itself included), a two-word phrase in more:
# one-off words are names and places, and most word pairs are chance neighbours, not skills.
MIN_ADS_WORD, MIN_ADS_PAIR = 2, 4
MIN_CORPUS = 50       # below this many ads, rarity is not judged (tests, tiny runs)
RARITY_CAP_AT = 5     # words in fewer ads than this weigh no more than one in 5 ads

# Common English plus words every job ad uses. Rarity (IDF) handles the rest.
STOP = set("""
a about above across after again against all also am an and any are as at be because been before
being below between both but by can could did do does doing down during each either etc few for from
further had has have having he her here hers him his how i if in into is it its itself just less like
may me might more most must my no nor not now of off on once only or other our ours out over own per
same shall she should so some such than that the their theirs them then there these they this those
through to too under until up upon us very via was we well were what when where whether which while
who whom whose why will with within without would yet you your yours
ability able across apply applicant applicants based benefit benefits best candidate candidates
career careers company culture day days degree description employee employees employer employment
environment equal etc excellent experience experienced great help highly ideal including job jobs
join just key level looking make new offer office opportunities opportunity people plus position
preferred qualification qualifications related relevant required requirement requirements
responsibilities responsibility role roles skill skills strong success successful support team teams
time today type use using want way work working world year years yrs within across ensure
""".split())


def plain_text(text: str) -> str:
    """Ad text without HTML (feeds send it escaped, sometimes twice)."""
    text = html.unescape(html.unescape(text or ""))
    return re.sub(r"<[^>]+>", " ", text)


def _stem(word: str) -> str:
    if not word.isalpha():
        return word             # node.js, c#, s4hana
    if len(word) > 6 and word.endswith("ing"):           # forecasting -> forecast, planning -> plan
        word = word[:-3]
        return word[:-1] if word[-1] == word[-2] and word[-1] not in "aeiouls" else word
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3] + "y"
    if len(word) > 3 and word.endswith("s") and not word.endswith(("ss", "us", "is")):
        return word[:-1]
    return word


def tokens(text: str) -> list[list[str]]:
    """Words per phrase. Phrases break at punctuation and stop words, so bigrams stay meaningful."""
    out = []
    for chunk in re.split(r"[,.;:!?()\[\]\n\r\t•|/\"']+(?:\s|$)|\n|[•|;()]", plain_text(text).lower()):
        phrase = []
        for w in re.findall(r"[a-z0-9][a-z0-9+#.\-]*[a-z0-9+#]|[a-z]", chunk):
            w = _stem(w.strip(".-"))
            if w in STOP or len(w) < 2 or re.fullmatch(r"\d{1,4}\+?|\d+\+", w):  # keep "20022"
                if phrase:
                    out.append(phrase)
                phrase = []
            else:
                phrase.append(w)
        if phrase:
            out.append(phrase)
    return out


def terms(text: str) -> Counter:
    """Word and two-word counts."""
    c: Counter = Counter()
    for phrase in tokens(text):
        c.update(phrase)
        c.update(f"{a} {b}" for a, b in zip(phrase, phrase[1:]))
    return c


@dataclass
class Rarity:
    """Inverse document frequency over a set of ads: log((N+1)/(df+1)) + 1."""
    docs: int = 0
    df: Counter = field(default_factory=Counter)

    def add(self, text: str) -> None:
        self.docs += 1
        self.df.update(set(terms(text)))

    def usable(self, term: str) -> bool:
        if self.docs < MIN_CORPUS:
            return True
        return self.df[term] >= (MIN_ADS_PAIR if " " in term else MIN_ADS_WORD)

    def weight(self, term: str) -> float:
        df = max(self.df[term], RARITY_CAP_AT) if self.docs >= MIN_CORPUS else self.df[term]
        return math.log((self.docs + 1) / (df + 1)) + 1


_RARITY = Rarity()


def set_corpus(texts) -> None:
    """Learn word rarity from all ads read in this run (the more ads, the better)."""
    global _RARITY
    r = Rarity()
    for t in texts:
        if t:
            r.add(t)
    _RARITY = r


def key_terms(ad: str, skip: set[str] = frozenset()) -> list[tuple[str, float]]:
    """The ad's most telling terms with their weights, best first."""
    counts = terms(ad)
    scored = [(t, (1 + math.log(n)) * _RARITY.weight(t)) for t, n in counts.items()
              if not (set(t.split()) & skip) and _RARITY.usable(t)]
    scored.sort(key=lambda s: -s[1])
    # Prefer "cash management" over its parts: drop a single word already inside a chosen pair.
    chosen: list[tuple[str, float]] = []
    for t, w in scored:
        if " " not in t and any(t in c.split() for c, _ in chosen if " " in c):
            continue
        chosen.append((t, w))
        if len(chosen) == KEY_TERMS:
            break
    return chosen


@dataclass
class Cv:
    text: str
    counts: Counter

    @classmethod
    def of(cls, text: str) -> "Cv":
        return cls(text, terms(text))


@dataclass
class CvMatch:
    share: float                 # 0-1: the match shown as a percentage
    similarity: float            # raw cosine similarity
    missing: list[str]           # skills the ad names that the CV does not (config/skills.txt)
    found: list[str] = field(default_factory=list)   # skills the ad names that the CV has


SKILLS_FILE = Path(__file__).resolve().parent.parent / "config" / "skills.txt"


@lru_cache(maxsize=None)
def skills_list(extra: tuple[str, ...] = ()) -> list[tuple[str, re.Pattern]]:
    """(name, pattern) per skill: the shared list plus a candidate's own keywords."""
    lines = SKILLS_FILE.read_text(encoding="utf-8").splitlines() if SKILLS_FILE.is_file() else []
    groups = [[n.strip() for n in line.split("|") if n.strip()]
              for line in lines if line.strip() and not line.lstrip().startswith("#")]
    known = {n.casefold() for g in groups for n in g}
    groups += [[k] for k in dict.fromkeys(extra) if k.casefold() not in known]
    return [(g[0], re.compile(r"(?<![\w.])(?:" + "|".join(re.escape(n) for n in g) + r")s?(?!\w)",
                              re.I)) for g in groups]


def skills_in(text: str, extra: tuple[str, ...] = ()) -> list[str]:
    return [name for name, pattern in skills_list(extra) if pattern.search(text)]


def vector(counts: Counter, skip: set[str] = frozenset()) -> dict[str, float]:
    return {t: (1 + math.log(n)) * _RARITY.weight(t) for t, n in counts.items()
            if not (set(t.split()) & skip) and (_RARITY.usable(t) or not _RARITY.df[t])}


def cosine(a: dict[str, float], b: dict[str, float]) -> float:
    dot = sum(w * b[t] for t, w in a.items() if t in b)
    norm = math.sqrt(sum(w * w for w in a.values())) * math.sqrt(sum(w * w for w in b.values()))
    return dot / norm if norm else 0.0


def match(ad: str, cv: Cv, skip: set[str] = frozenset(),
          extra_skills: tuple[str, ...] = ()) -> CvMatch | None:
    ad_counts = terms(ad)
    if not ad_counts:
        return None
    sim = cosine(vector(ad_counts, skip), vector(cv.counts))
    share = min(1.0, max(0.0, (sim - SIMILARITY_FLOOR) / (SIMILARITY_FULL - SIMILARITY_FLOOR)))
    asked = skills_in(plain_text(ad), extra_skills)
    has = set(skills_in(cv.text, extra_skills))
    return CvMatch(share, sim, [s for s in asked if s not in has], [s for s in asked if s in has])


def read_cv(path: Path) -> str:
    """Text of a .docx, .txt or .md CV; '' when the file cannot be read."""
    try:
        if path.suffix.lower() == ".docx":
            with zipfile.ZipFile(path) as z:
                xml = z.read("word/document.xml").decode("utf-8", "ignore")
            xml = re.sub(r"</w:p>|<w:br/>|<w:tab/>", "\n", xml)
            return html.unescape(re.sub(r"<[^>]+>", "", xml))
        if path.suffix.lower() in (".txt", ".md"):
            return path.read_text(encoding="utf-8", errors="ignore")
    except (OSError, KeyError, zipfile.BadZipFile):
        pass
    return ""


@lru_cache(maxsize=None)
def read_cv_cached(path: str) -> Cv:
    return Cv.of(read_cv(Path(path)))


def candidate_cvs(folder: Path, prefs) -> dict[str, Cv]:
    """{cv path as written in the preferences: the CV} for each distinct CV that could be read."""
    out = {}
    for role in prefs.roles.values():
        if role.cv not in out and (cv := read_cv_cached(str(folder / role.cv))).text.strip():
            out[role.cv] = cv
    return out


def cv_label(cv: str) -> str:
    """Short name for the page: 'cv/PR_CV_Principal_AI.docx' -> 'Principal AI'."""
    name = Path(cv).stem
    name = re.sub(r"(?i)^.*?_cv_", "", name)
    return name.replace("_", " ").strip() or Path(cv).stem
