"""Loads and validates settings, sources and the private profile."""
from __future__ import annotations

import logging
import re
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml
from pydantic import Field, ValidationError, field_validator, model_validator

from .models import Profile, Strict

ROOT = Path.cwd()


class ConfigError(Exception):
    """A problem the person can fix by editing a file. Never contains private values."""


class Search(Strict):
    target_roles: list[str]
    other_roles: list[str] = []       # kept only when the job is a close match
    exclude_title_words: list[str] = []
    target_companies: list[str] = []  # empty = all companies
    exclude_companies: list[str] = []
    employment_types: list[str] = ["full-time", "contract"]
    us_only: bool = True
    keep_unknown_location: bool = True
    max_age_days: int = Field(7, ge=1, le=365)
    fresh_hours: int = Field(24, ge=1)
    keep_undated: bool = True


class Weights(Strict):
    skills: float = 35
    experience: float = 25
    education: float = 15
    projects: float = 15
    preferences: float = 10

    @model_validator(mode="after")
    def _sum(self):
        vals = [self.skills, self.experience, self.education, self.projects, self.preferences]
        if min(vals) < 0 or abs(sum(vals) - 100) > 0.01:
            raise ValueError("weights must be zero or more and add up to 100")
        return self


class Matching(Strict):
    weights: Weights = Weights()
    strong: float = 80
    good: float = 65
    moderate: float = 50
    max_experience_gap_years: float = Field(2, ge=0)
    max_required_years: float | None = Field(None, ge=0)     # never show a job that requires more than this
    no_sponsorship_penalty: float = Field(0, ge=0, le=50)    # points taken off when it says it won't sponsor and you will need it

    @model_validator(mode="after")
    def _order(self):
        if not self.strong > self.good > self.moderate > 0:
            raise ValueError("thresholds must descend: strong, good, moderate")
        return self


class ResumeCfg(Strict):
    max_pages: float = Field(1.5, ge=1, le=2)  # 1.5 = one page and a half
    projects: int = Field(4, ge=0, le=5)
    bullets_per_job: int = Field(7, ge=1, le=8)
    bullets_per_project: int = Field(2, ge=1, le=5)
    coverage_target: float = Field(0.8, ge=0, le=1)


class Applications(Strict):
    batch_size: int = Field(3, ge=1, le=5)
    company_cooldown_days: int = Field(30, ge=0)
    company_cooldowns: dict[str, int] = {}
    follow_up_days: int = Field(7, ge=1)


class Schedule(Strict):
    timezone: str = "America/New_York"
    times: list[str] = ["10:00", "12:00"]

    @field_validator("timezone")
    @classmethod
    def _tz(cls, v: str) -> str:
        try:
            ZoneInfo(v)
        except Exception:
            raise ValueError(f"unknown timezone {v!r}")
        return v

    @field_validator("times")
    @classmethod
    def _times(cls, v: list[str]) -> list[str]:
        for t in v:
            if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", t):
                raise ValueError(f"{t!r} is not a 24-hour HH:MM time (quote it in YAML)")
        if not v:
            raise ValueError("needs at least one time")
        return sorted(set(v))


class EmailCfg(Strict):
    enabled: bool = False


class Notifications(Strict):
    console: bool = True
    desktop: bool = False
    email: EmailCfg = EmailCfg()


class LLM(Strict):
    enabled: bool = False
    allow_candidate_data: bool = False
    model: str = "claude-opus-5-6"


class Settings(Strict):
    private_dir: Path = Path("private")
    search: Search
    matching: Matching = Matching()
    resume: ResumeCfg = ResumeCfg()
    applications: Applications = Applications()
    schedule: Schedule = Schedule()
    notifications: Notifications = Notifications()
    llm: LLM = LLM()

    @property
    def db(self) -> Path:
        return self.private_dir / "jobs.db"


class Source(Strict):
    type: str
    enabled: bool = True
    company: str = ""          # display name
    board: str = ""            # board token or company identifier
    host: str = ""             # Workday only
    site: str = ""             # Workday only
    search: list[str] = []     # search words, for sources that search on their side
    urls: list[str] = []       # careers_page only
    max_results: int = Field(100, ge=1, le=1000)  # workday, smartrecruiters and amazon only
    min_hours_between_runs: float = Field(0, ge=0)

    @property
    def label(self) -> str:
        return ":".join(x for x in (self.type, self.board or self.company) if x)


class Sources(Strict):
    sources: list[Source]


def _load(path: Path, model, hint: str):
    if not path.exists():
        raise ConfigError(f"{path} does not exist. {hint}")
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as e:
        mark = getattr(e, "problem_mark", None)
        raise ConfigError(f"{path} is not valid YAML" + (f" (line {mark.line + 1})" if mark else "")) from None
    try:
        return model.model_validate(data or {})
    except ValidationError as e:
        # Report where and why, never the value: a profile holds private data.
        lines = [f"  {'.'.join(map(str, x['loc'])) or 'file'}: {x['msg']}" for x in e.errors()]
        raise ConfigError(f"{path} needs fixing:\n" + "\n".join(lines)) from None


def _local(path: Path) -> Path:
    """config/settings.local.yaml, if present, is used instead of config/settings.yaml."""
    alt = path.with_name(f"{path.stem}.local{path.suffix}")
    return alt if alt.exists() else path


def load_settings(path: str | Path = "config/settings.yaml") -> Settings:
    return _load(_local(Path(path)), Settings, "Run this from the project folder.")


def load_sources(path: str | Path = "config/sources.yaml") -> list[Source]:
    return _load(_local(Path(path)), Sources, "Run this from the project folder.").sources


def load_profile(path: str | Path) -> Profile:
    return _load(Path(path), Profile, "Run `python -m jobassist init`, then fill it in.")


class Redact(logging.Filter):
    """Keeps emails, phone numbers and keys out of the logs."""
    RULES = [
        (re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+"), "[email]"),
        (re.compile(r"(?<![\w/])\+?\d?[\s.(-]{0,2}\d{3}[\s.)-]{1,2}\d{3}[\s.-]\d{4}\b"), "[phone]"),
        (re.compile(r"(?i)\b(password|token|secret|api[_-]?key|authorization)\b(\s*[=:]\s*)\S+"), r"\1\2[hidden]"),
        (re.compile(r"\bsk-[\w-]{10,}"), "[hidden]"),
    ]

    @classmethod
    def clean(cls, s: str) -> str:
        for rx, sub in cls.RULES:
            s = rx.sub(sub, s)
        return s

    def filter(self, record: logging.LogRecord) -> bool:
        record.msg, record.args = self.clean(record.getMessage()), None
        return True


def setup_logging(verbose: bool = False) -> None:
    h = logging.StreamHandler()
    h.addFilter(Redact())
    h.setFormatter(logging.Formatter("%(levelname)s %(message)s"))
    logging.basicConfig(level=logging.INFO if verbose else logging.WARNING, handlers=[h], force=True)
