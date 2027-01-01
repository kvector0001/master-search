"""Load and validate global settings and candidate folders.

Nothing here is specific to one candidate: every value comes from config/settings.yaml
or DATA/<id>/. Unknown keys are rejected so a typo is reported, not silently ignored.
"""
from __future__ import annotations

import csv
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import yaml
from dotenv import dotenv_values
from pydantic import (BaseModel, ConfigDict, Field, SecretStr, ValidationError,
                      field_validator, model_validator)

ROOT = Path(__file__).resolve().parent.parent
PREFERENCES = "1_preferences.yaml"
LOGINS = "3_logins.env"


class ConfigError(Exception):
    """A problem in a config file, worded for the person editing it."""


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


# ---------- config/settings.yaml ----------

class Schedule(Strict):
    collect_daily_at: str = Field(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    apply_daily_at: str = Field(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")


class RateLimits(Strict):
    page_delay_seconds: tuple[float, float]
    max_pages_per_source: int = Field(ge=1)

    @field_validator("page_delay_seconds")
    @classmethod
    def _ordered(cls, v):
        if not 0 < v[0] <= v[1]:
            raise ValueError("must be [shortest, longest], both above 0")
        return v


class NaukriSettings(Strict):
    pages_per_search: int = Field(default=2, ge=1, le=5)   # 20 jobs a page
    job_age_days: int = Field(default=3, ge=1, le=30)      # only jobs posted in the last N days
    max_ads_per_run: int = Field(default=25, ge=0, le=60)  # full ads opened per candidate per run


class Google(Strict):
    service_account_file: str
    sheet_columns: list[str]
    status_values: list[str]

    @field_validator("sheet_columns")
    @classmethod
    def _needed_columns(cls, v):
        missing = {"url", "status"} - set(v)
        if missing:
            raise ValueError(f"must include {sorted(missing)}")
        return v


class Settings(Strict):
    candidates_folder: str
    runtime_folder: str
    active_candidates: list[str] = Field(min_length=1)
    schedule: Schedule
    sources: dict[str, bool]
    rate_limits: RateLimits
    naukri: NaukriSettings = NaukriSettings()
    dealbreakers_for_all: list[Dealbreaker] = []
    scoring_version: int = Field(default=1, ge=1, le=3)   # see score.py; 3 needs a candidate `skills:` list
    fx_rates_date: str = ""
    fx_rates_to_inr: dict[str, float] = {}               # for showing stated pay in INR LPA   # added to every candidate's own dealbreakers
    google: Google

    @property
    def runtime_dir(self) -> Path:
        return Path(os.path.expandvars(self.runtime_folder)).expanduser()

    @property
    def service_account_path(self) -> Path:
        return ROOT / os.path.expandvars(self.google.service_account_file)

    def database(self, candidate_id: str) -> Path:
        return self.runtime_dir / "db" / candidate_id / "jobs.sqlite"

    @property
    def ad_cache(self) -> Path:
        return self.runtime_dir / "db" / "ad_texts.sqlite"

    @property
    def company_checks(self) -> Path:
        return self.runtime_dir / "db" / "company_checks.sqlite"

    def output(self, candidate_id: str) -> Path:
        # 18 Dec 2026: in the person's own folder (DATA/<id>/output, never uploaded); was runtime/output.
        return ROOT / self.candidates_folder / candidate_id / "output"

    def browser_profile(self, candidate_id: str) -> Path:
        return self.runtime_dir / "browser-profiles" / candidate_id


# ---------- 1_preferences.yaml ----------

class Person(Strict):
    id: str
    full_name: str
    email: str = Field(pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    phone: str
    home: str
    total_experience_years: float = Field(ge=0, le=60)
    current_title: str
    current_employer: str
    notice_period_days: int | None = None
    linkedin_url: str | None = None


class MustHave(Strict):
    id: str
    rule: str


class GoodToHave(MustHave):
    points: int  # the most the rule can add

    @field_validator("points", mode="before")
    @classmethod
    def _points(cls, v):
        """Accept 10 or "up to 10"."""
        m = re.fullmatch(r"(?:up to\s+)?(\d+)", str(v).strip(), re.I)
        if not m:
            raise ValueError('use a number, or "up to <number>"')
        return int(m.group(1))


class NearHome(Strict):
    """Onsite/hybrid area. Named <city>_near_home, with an optional other_<city> rule."""
    city: str
    home_pin: str | None = None
    max_commute_km: float | None = Field(default=None, gt=0)
    accept_areas: list[str] = []
    reject_areas: list[str] = []  # checked first
    other_in_city: Literal["flag_for_review", "reject", "accept"] = "flag_for_review"
    # 22 Dec 2026: areas that earn a small nudge for a short commute (not a filter); points not used yet.
    prefer_areas: list[str] = []
    prefer_areas_points: int = Field(default=0, ge=0, le=10)
    # Map position of home (an area centre is enough), for the distance shown on each card.
    home_lat: float | None = Field(default=None, ge=-90, le=90)
    home_lon: float | None = Field(default=None, ge=-180, le=180)

    @model_validator(mode="after")
    def _some_area_allowed(self):
        if not self.accept_areas and self.other_in_city == "reject":
            raise ValueError("accept_areas is empty and other areas are rejected, "
                             "so every onsite job would be dropped")
        return self


class Location(Strict):
    relocation: bool
    remote: bool
    near_home: list[NearHome]
    reject: list[str] = []

    @model_validator(mode="before")
    @classmethod
    def _expand(cls, raw):
        if not isinstance(raw, dict) or "allowed" not in raw:
            raise ValueError("needs an 'allowed' list, e.g. [remote, bengaluru_near_home]")
        raw = dict(raw)
        allowed = raw.pop("allowed") or []
        if not allowed:
            raise ValueError("'allowed' is empty, so every job would be dropped")
        near = []
        for name in allowed:
            if name == "remote":
                continue
            city, suffix, _ = name.partition("_near_home")
            section = raw.pop(name, None)
            if not suffix or not isinstance(section, dict):
                raise ValueError(f"'{name}' is in 'allowed' but is not 'remote' or a "
                                 f"'<city>_near_home' section below it")
            section = {**section, "city": city}
            if f"other_{city}" in section:
                section["other_in_city"] = section.pop(f"other_{city}")
            near.append(section)
        return {**raw, "remote": "remote" in allowed, "near_home": near}


class Tier(Strict):
    tier: int = Field(ge=1)
    name: str
    rule: str | None = None
    countries: list[str] = []
    markets: list[str] = []
    score_boost: int = Field(ge=0)


class Companies(Strict):
    preference_tiers: list[Tier] = []
    watch_list: str
    include_types: list[str] = []
    exclude_companies: list[str] = []


class Role(Strict):
    cv: str
    titles: list[str] = Field(min_length=1)


class Seniority(Strict):
    min_years_required: int = Field(ge=0)
    max_years_required: int
    # For open-ended asks like "10+ years": too junior only below this. Blank = min_years_required.
    # ("5-10 years" is judged by its top, 10; "10+" means 10 or more, so it can deserve a lower bar.)
    min_years_open_ended: int | None = Field(default=None, ge=0)
    # Strict floor on the LOWER end of what the ad asks: "8-12" or "10+" is dropped when this is 12.
    # Blank = not used. (18 Dec 2026: PR - experience asked must start at 12 or more.)
    min_years_lower_end: int | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def _ordered(self):
        if self.min_years_required > self.max_years_required:
            raise ValueError("min_years_required is above max_years_required")
        return self


class Dealbreaker(Strict):
    name: str
    title_has: list[str] = []
    text_has: list[str] = []

    @model_validator(mode="after")
    def _has_words(self):
        if not (self.title_has or self.text_has):
            raise ValueError("needs words in title_has or text_has")
        return self


class CoreSkills(Strict):
    """The ad must name at least one word from each NON-EMPTY group (must_have id: core_skills)."""
    domain: list[str] = []                    # the field the person works in; [] = any field
    craft: list[str] = Field(min_length=1)    # what the person actually does


class Penalty(Strict):
    """Minus points (never drops) when the title or ad names one of these."""
    name: str
    title_has: list[str] = []
    text_has: list[str] = []
    points: int = Field(lt=0)


class Match(Strict):
    core_skills: CoreSkills | None = None
    # Scoring 2: these titles get full role fit; other wanted titles get less. [] = all equal.
    top_titles: list[str] = []
    penalties: list[Penalty] = []
    # Scoring 3 filters (31 Dec 2026), on by default (PR). Off for a person whose wanted roles are often
    # planning or analytics manager jobs whose ads do not talk about leading people, or "Lead" titles.
    require_people_leadership: bool = True     # drop ads with no sign of leading people
    drop_lead_titles: bool = True              # drop "Lead ..." titles as a step down (not his own titles)


class Compensation(Strict):
    min_ctc_inr_lpa: float | None = None
    current_ctc_inr_lpa: float | None = None
    expected_ctc_inr_lpa: float | None = None


class AutoPick(Strict):
    """Jobs the tool picks for auto-apply by itself (17 Dec 2026). All rules must hold.

    off: never. trial: tagged on the page as "would auto-apply", nothing sent. on: applied at 7 pm
    unless the person clicks "Don't apply" and saves the apply list.
    """
    mode: Literal["off", "trial", "on"] = "off"
    min_score: int = Field(default=60, ge=0, le=100)
    min_cv_match: int = Field(default=50, ge=0, le=100)     # percent
    per_day: int = Field(default=5, ge=0, le=15)            # per site (Naukri, iimjobs, Hirist), 22 Dec 2026
    # A job in a home city whose ad names no area ("Bengaluru") has an unconfirmed place. false: never
    # auto-picked unless a known office is within max_commute_km; true: auto-picked too (22 Dec 2026).
    city_without_area: bool = False


class Apply(Strict):
    auto_pick: AutoPick = AutoPick()
    auto_apply_on: list[str] = []
    manual_on: list[str] = []
    daily_apply_cap: int = Field(ge=0, le=15)   # D3: never more than 15 a day
    min_score_to_list: int = Field(ge=0, le=100)
    cover_note: bool = False
    # Recruiter questions on Naukri's apply chat (23 Dec 2026, D3 revised): off = leave them to the
    # person; check = read the first question and log the answer it would give, send nothing;
    # on = answer fixed facts from the preferences (answers.py), stop at the first it cannot answer.
    answer_questions: Literal["off", "check", "on"] = "off"
    # easyapply.py (25 Dec 2026): jobs a day from iimjobs/Hirist's own matches, not the page's scores; 0 = off
    easy_apply_per_day: int = Field(default=0, ge=0, le=10)
    # naukri_profile.py (30 Dec 2026): headline touch, CV re-upload, recruiter actions, application
    # status, job invites once a day. off; check = read and save the pages, change nothing; on = also
    # steps 1 and 2 (the only changes it makes).
    profile_refresh: Literal["off", "check", "on"] = "off"
    # 1 Jan 2027 (user): the two edits every 2-3 days, not daily: the gap to the next edit is picked at
    # random between these two numbers of days. The pages are still read every day.
    profile_edit_days: tuple[int, int] = (1, 1)

    @field_validator("profile_edit_days")
    @classmethod
    def _edit_gap(cls, v):
        if not 1 <= v[0] <= v[1] <= 14:
            raise ValueError("profile_edit_days: two whole days, smallest first, 1 to 14, e.g. [2, 3]")
        return v

    @field_validator("auto_apply_on")
    @classmethod
    def _naukri_only(cls, v):
        # iimjobs and Hirist added 17 Dec 2026 (Info Edge sites, like Naukri). Never LinkedIn (D2)
        # or company portals (D4).
        if extra := {s.lower() for s in v} - {"naukri", "iimjobs", "hirist"}:
            raise ValueError(f"{sorted(extra)} cannot be auto-applied; only naukri, iimjobs and hirist can "
                             "(decisions D2-D4 in CLAUDE.md)")
        return [s.lower() for s in v]


class PageFilter(Strict):
    """A person's own tick box on their page (18 Dec 2026). Every condition given must hold."""
    name: str
    note: str = ""
    tiers: list[int] = []                 # employer tier, e.g. [1] for Gulf-HQ
    gulf_remote: bool = False             # the green cards
    places: list[str] = []                # location_bucket: remote, near home, check location
    employer_countries: list[str] = []    # HQ country of the employer ("India", "UAE"...)
    not_employer_countries: list[str] = []
    sources: list[str] = []               # where it was found: naukri, linkedin, himalayas, greenhouse...
    not_sources: list[str] = []
    min_pay_lpa: float | None = None      # stated pay (top of the range) at least this
    pay_above_expected_pct: float | None = None   # stated pay >= expected CTC + this %
    max_km: float | None = None           # distance from home
    skills_any: list[str] = []            # his strong skills the ad asks for (skill groups)
    words_any: list[str] = []             # in the title or the ad text shown
    title_any: list[str] = []
    levels: list[str] = []                # words of the level: "next step", "same level"
    min_score: int | None = None
    no_gaps: bool = False
    full_ad: bool = False                 # the whole ad was read
    new_today: bool = False


class Preferences(Strict):
    sheet_url: str | None = Field(
        default=None, pattern=r"^https://docs\.google\.com/spreadsheets/d/[\w-]+")
    candidate: Person
    must_have: list[MustHave] = Field(min_length=1)
    good_to_have: list[GoodToHave] = []
    location: Location
    companies: Companies
    roles: dict[str, Role] = Field(min_length=1)
    seniority: Seniority
    boost_keywords: list[str] = []
    languages: list[str] = Field(min_length=1)  # a job requiring any other is dropped
    dealbreakers: list[Dealbreaker] = []
    match: Match = Match()
    compensation: Compensation
    apply: Apply
    screening_answers: dict[str, str | None] = {}
    # Years in a skill, for "how many years of experience in X" (skill group name or a word; None = ask me)
    skill_years: dict[str, float | None] = {}
    # Answers the person gave to recruiter questions seen before: a phrase of the question -> the answer
    question_answers: dict[str, str | float | None] = {}
    # Scoring 3: rating -> skill groups from config/skill_groups.yaml. 5 owns it ... 1 barely,
    # -1 does not do it (a job built on it is dropped). Groups not listed count as unknown.
    skills: dict[int, list[str]] = {}
    page_filters: list[PageFilter] = []   # the person's own quick filters on their page
    # Companies the person prefers (24 Dec 2026): with the watch list they get the page's "Preferred" filter
    preferred_companies: list[str] = []
    # 'Applied jobs' Google Sheet (25 Dec 2026): every applied job, one tab per person (applied_sheet.py)
    applied_sheet_url: str | None = None
    applied_sheet_tab: str | None = None

    @field_validator("skills")
    @classmethod
    def _ratings(cls, v):
        if bad := sorted(k for k in v if not -1 <= k <= 5 or k == 0):
            raise ValueError(f"ratings must be -1 or 1 to 5, got {bad}")
        return v

    def rated(self) -> dict[str, int]:
        """Skill group (lower case) -> rating."""
        return {name.strip().casefold(): r for r, names in self.skills.items() for name in names}

    @property
    def sheet_id(self) -> str | None:
        return self.sheet_url.split("/d/")[1].split("/")[0].split("?")[0] if self.sheet_url else None

    @model_validator(mode="after")
    def _core_skills_defined(self):
        if any(r.id == "core_skills" for r in self.must_have) and not self.match.core_skills:
            raise ValueError("must_have has core_skills but match.core_skills is missing")
        return self

    @field_validator("must_have", "good_to_have")
    @classmethod
    def _unique_ids(cls, v):
        ids = [r.id for r in v]
        if dup := sorted({i for i in ids if ids.count(i) > 1}):
            raise ValueError(f"id used twice: {dup}")
        return v


# ---------- 2_target_companies.csv ----------

class TargetCompany(Strict):
    company: str = Field(min_length=1)
    country: str = ""
    type: str = ""
    careers_url: str = Field(default="", pattern=r"^(https?://\S+)?$")
    notes: str = ""


# ---------- 3_logins.env (optional) ----------

class Logins(BaseModel):
    """Passwords are SecretStr so printing or logging this object never shows them."""
    model_config = ConfigDict(extra="ignore")
    NAUKRI_EMAIL: str = ""
    NAUKRI_PASSWORD: SecretStr = SecretStr("")
    LINKEDIN_EMAIL: str = ""
    LINKEDIN_PASSWORD: SecretStr = SecretStr("")
    JOB_ALERTS_EMAIL: str = ""                              # inbox the job sites send alerts to
    JOB_ALERTS_APP_PASSWORD: SecretStr = SecretStr("")      # Gmail app password, read-only use
    FREEHIRE_API_KEY: SecretStr = SecretStr("")             # freehire.me personal key (free account), 22 Dec 2026


@dataclass(frozen=True)
class Candidate:
    id: str
    folder: Path
    prefs: Preferences
    watch_list: list[TargetCompany]
    logins: Logins


# ---------- loading ----------

def in_onedrive(path: Path) -> bool:
    return any(p.lower().startswith("onedrive") for p in path.resolve().parts)


def _validate(model, data, source: str):
    try:
        return model.model_validate(data)
    except ValidationError as e:
        lines = [f"  {'.'.join(map(str, err['loc'])) or '(top level)'}: "
                 f"{err['msg'].removeprefix('Value error, ')}" for err in e.errors()]
        raise ConfigError(f"{source}:\n" + "\n".join(lines)) from None


def _read_yaml(path: Path):
    try:
        return yaml.safe_load(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        raise ConfigError(f"{path}: file not found") from None
    except (yaml.YAMLError, UnicodeDecodeError) as e:
        raise ConfigError(f"{path}: not readable as YAML\n  {e}") from None


def load_settings(root: Path = ROOT) -> Settings:
    path = root / "config" / "settings.yaml"
    settings = _validate(Settings, _read_yaml(path), str(path))
    runtime = settings.runtime_dir
    if not runtime.is_absolute() or "%" in str(runtime):
        raise ConfigError(f"{path}:\n  runtime_folder: must be a full path, got {runtime}")
    if in_onedrive(runtime):
        raise ConfigError(f"{path}:\n  runtime_folder: {runtime} is inside OneDrive; "
                          "browser logins must not be synced")
    return settings


def _load_watch_list(path: Path) -> list[TargetCompany]:
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        raise ConfigError(f"{path}: file not found") from None
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("cp1252", errors="replace")  # Excel's plain "CSV" format
    reader = csv.DictReader(text.splitlines())
    if "company" not in (reader.fieldnames or []):
        raise ConfigError(f"{path}: first line must be company,country,type,careers_url,notes")
    out, seen = [], set()
    for row in reader:
        where = f"{path} line {reader.line_num}"
        if None in row:
            raise ConfigError(f"{where}: too many columns; put quotes around text with commas")
        row = {k: v or "" for k, v in row.items()}
        if not any(v.strip() for v in row.values()):
            continue
        company = _validate(TargetCompany, row, where)
        if company.company.casefold() in seen:
            raise ConfigError(f"{where}: {company.company} is listed twice")
        seen.add(company.company.casefold())
        out.append(company)
    return out


def _fill_careers_urls(companies: list[TargetCompany], root: Path) -> None:
    """Blank careers_url -> the shared list in config/careers_sites.csv, if it is there."""
    path = root / "config" / "careers_sites.csv"
    with path.open(encoding="utf-8-sig", newline="") as f:
        known = {r["company"].casefold(): r["careers_url"] for r in csv.DictReader(f)}
    for c in companies:
        c.careers_url = c.careers_url or known.get(c.company.casefold(), "")


def load_candidate(candidate_id: str, settings: Settings, root: Path = ROOT) -> Candidate:
    folder = root / settings.candidates_folder / candidate_id
    if not folder.is_dir():
        raise ConfigError(f"No candidate folder {folder}")
    path = folder / PREFERENCES
    prefs = _validate(Preferences, _read_yaml(path), str(path))
    prefs.dealbreakers = prefs.dealbreakers + list(settings.dealbreakers_for_all)
    # Catches a copied folder that still carries the previous person's details.
    if prefs.candidate.id != candidate_id:
        raise ConfigError(f"{path}:\n  candidate.id: is '{prefs.candidate.id}' but the folder is "
                          f"'{candidate_id}'. Update all personal details in this file.")
    for name, role in prefs.roles.items():
        if not (folder / role.cv).is_file():
            raise ConfigError(f"{path}:\n  roles.{name}.cv: file not found: {role.cv}")

    logins_path = folder / LOGINS
    logins = Logins()
    if logins_path.is_file():
        if in_onedrive(logins_path):
            raise ConfigError(f"{logins_path}: is inside OneDrive. Move the project to a local "
                              r"folder such as C:\MasterSearch, and delete this copy.")
        logins = Logins(**{k: v or "" for k, v in dotenv_values(logins_path).items()})
    watch_list = _load_watch_list(folder / prefs.companies.watch_list)
    _fill_careers_urls(watch_list, root)
    return Candidate(candidate_id, folder, prefs, watch_list, logins)


def load_active_candidates(settings: Settings, root: Path = ROOT) -> list[Candidate]:
    candidates = [load_candidate(c, settings, root) for c in settings.active_candidates]
    owner: dict[tuple[str, str], str] = {}
    for c in candidates:
        for field, value in (("email", c.prefs.candidate.email.casefold()),
                             ("sheet_url", c.prefs.sheet_id)):
            if value and (other := owner.setdefault((field, value), c.id)) != c.id:
                raise ConfigError(f"{c.id} and {other} have the same {field}. "
                                  "Was a folder copied without updating it?")
    return candidates


def open_todos(candidate: Candidate) -> list[str]:
    """Lines in the preferences file still marked TODO."""
    lines = (candidate.folder / PREFERENCES).read_text(encoding="utf-8-sig").splitlines()
    return [f"line {n}: {line.strip()}" for n, line in enumerate(lines, 1)
            if "# TODO" in line]


Settings.model_rebuild()  # Settings refers to Dealbreaker, defined further down
