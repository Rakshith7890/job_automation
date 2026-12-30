"""Validated data shapes shared by every module."""
from __future__ import annotations

from datetime import date, datetime, timezone
from enum import Enum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class Strict(BaseModel):
    """Rejects unknown keys so a typo in a YAML file is an error, not a silent no-op."""
    model_config = ConfigDict(extra="forbid")


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Status(str, Enum):
    DISCOVERED = "Discovered"
    SHORTLISTED = "Shortlisted"
    RESUME_GENERATED = "Resume generated"
    PREPARED = "Application prepared"
    APPLIED = "Applied"
    RECRUITER = "Recruiter contacted"
    INTERVIEW = "Interview scheduled"
    ASSESSMENT = "Assessment pending"
    REJECTED = "Rejected"
    OFFER = "Offer received"
    WITHDRAWN = "Withdrawn"
    INELIGIBLE = "Ineligible"
    SUSPICIOUS = "Suspicious"


class Safety(str, Enum):
    OK = "No warnings"
    CAUTION = "Caution"
    SUSPICIOUS = "Suspicious"


class Job(BaseModel):
    source: str
    source_id: str = ""
    title: str
    company: str
    location: str = ""
    posted_at: datetime | None = None
    salary_min: float | None = None
    salary_max: float | None = None
    salary_currency: str = ""
    salary_interval: str = ""
    description: str = ""
    employment_type: str = ""
    workplace: Literal["remote", "hybrid", "on-site", ""] = ""
    url: str
    requisition_id: str = ""
    # Filled in by analysis of the description
    required_skills: list[str] = []
    preferred_skills: list[str] = []
    experience_text: str = ""
    work_authorization: str = ""

    @field_validator("title", "company", "url")
    @classmethod
    def _not_blank(cls, v: str) -> str:
        v = " ".join(v.split())
        if not v:
            raise ValueError("must not be blank")
        return v

    @field_validator("url")
    @classmethod
    def _http_only(cls, v: str) -> str:
        if not v.lower().startswith(("https://", "http://")):
            raise ValueError("must be an http(s) address")
        return v

    @field_validator("posted_at")
    @classmethod
    def _aware(cls, v: datetime | None) -> datetime | None:
        return v.replace(tzinfo=timezone.utc) if v and v.tzinfo is None else v


# ---------------------------------------------------------------- candidate profile

class Contact(Strict):
    first_name: str
    last_name: str
    email: str
    phone: str = ""
    city: str = ""
    state: str = ""
    country: str = "United States"
    linkedin: str = ""
    github: str = ""
    website: str = ""

    @property
    def full_name(self) -> str:
        return f"{self.first_name} {self.last_name}".strip()


class WorkAuthorization(Strict):
    """None means "not stated": the app then flags the question rather than guessing."""
    authorized_in_us: bool | None = None
    requires_sponsorship: bool | None = None  # now or later
    authorized_until: str | None = None       # YYYY-MM: until then you can work without sponsorship
    student_authorization: bool = False       # it comes from OPT, STEM OPT or CPT
    us_citizen: bool | None = None
    permanent_resident: bool | None = None
    security_clearance: bool | None = None

    @field_validator("authorized_until")
    @classmethod
    def _until(cls, v: str | None) -> str | None:
        return _month(v) if v else None

    def can_start_without_sponsorship(self, today: date | None = None) -> bool:
        return bool(self.authorized_in_us and self.authorized_until and self.authorized_until > (today or date.today()).strftime("%Y-%m"))


DEGREES = {"associate": 1, "bachelor": 2, "master": 3, "phd": 4}


class Education(Strict):
    degree: Literal["associate", "bachelor", "master", "phd"]
    title: str
    field: str
    school: str
    location: str = ""
    start: str = ""
    end: str = ""
    gpa: str = ""
    completed: bool = True
    coursework: list[str] = []  # course names; the ones closest to the job come first on a resume


class Achievement(Strict):
    """One true statement about you. Resumes are assembled only from these."""
    text: str
    always: bool = False  # your strongest line: it leads its job on every resume
    skills: list[str] = []


def _month(v: str) -> str:
    datetime.strptime(v, "%Y-%m")
    return v


class Experience(Strict):
    title: str
    company: str
    location: str = ""
    start: str
    end: str | None = None  # None = current job
    industry: str = ""
    counts_as_professional: bool = True
    achievements: list[Achievement]

    @field_validator("start", "end")
    @classmethod
    def _check_month(cls, v: str | None) -> str | None:
        return _month(v) if v else None

    @model_validator(mode="after")
    def _order(self):
        if self.end and self.end < self.start:
            raise ValueError(f"{self.company}: end is before start")
        return self


class Project(Strict):
    name: str
    kind: Literal["project", "research"] = "project"
    stack: list[str] = []
    date: str = ""
    url: str = ""
    achievements: list[Achievement]
    highlight_for: list[str] = []  # job titles where this belongs first, such as "Network Analyst"


class Preferences(Strict):
    locations: list[str] = []
    willing_to_relocate: bool | None = None
    workplace: list[Literal["remote", "hybrid", "on-site"]] = ["remote", "hybrid", "on-site"]
    minimum_salary: float | None = None


class ApprovedAnswer(Strict):
    """Your own answer to a non-sensitive form question, used when the label contains `question`."""
    question: str = Field(min_length=4)
    answer: str


class Profile(Strict):
    contact: Contact
    headline: str
    work_authorization: WorkAuthorization = WorkAuthorization()
    education: list[Education] = []
    experience: list[Experience] = []
    projects: list[Project] = []
    skills: dict[str, list[str]]
    studied: list[str] = []  # known only from courses and labs: labelled that way, and counts half in the score
    certifications: list[str] = []
    preferences: Preferences = Preferences()
    approved_answers: list[ApprovedAnswer] = []

    def years(self, today: date | None = None) -> float:
        """Professional years, counting overlapping jobs once."""
        today = today or date.today()
        months: set[int] = set()
        for e in self.experience:
            if e.counts_as_professional:
                y, m = map(int, e.start.split("-"))
                y2, m2 = map(int, e.end.split("-")) if e.end else (today.year, today.month)
                months.update(range(y * 12 + m, y2 * 12 + m2 + 1))
        return round(len(months) / 12, 1)

    def degree_level(self) -> int:
        return max((DEGREES[e.degree] for e in self.education if e.completed), default=0)


# ---------------------------------------------------------------- analysis results

class Finding(BaseModel):
    text: str
    evidence: str = ""
    verified: bool = False  # True = stated as a requirement; False = inferred


class JobAnalysis(BaseModel):
    required_skills: list[str] = []
    preferred_skills: list[str] = []
    mentioned_skills: list[str] = []
    responsibilities: list[str] = []
    objectives: list[str] = []
    competencies: list[str] = []
    min_years: float | None = None
    max_years: float | None = None
    years_verified: bool = False
    years_evidence: str = ""
    degree: int = 0
    degree_verified: bool = False
    degree_evidence: str = ""
    no_sponsorship: str = ""
    never_sponsorship: str = ""  # it rules out needing sponsorship later, too
    no_student_permit: str = ""
    export_license: str = ""     # others may be hired if a license is granted
    us_person: str = ""          # citizens and permanent residents only
    offers_sponsorship: str = ""
    citizenship: str = ""
    clearance: str = ""
    clearance_later: str = ""  # you may obtain it after joining

    @property
    def all_skills(self) -> list[str]:
        return list(dict.fromkeys(self.required_skills + self.preferred_skills + self.mentioned_skills))


class MatchResult(BaseModel):
    score: float
    category: str
    parts: dict[str, float]
    weights: dict[str, float]
    eligible: bool
    blockers: list[Finding] = []
    check_yourself: list[str] = []
    reasons: list[str] = []
    missing: list[Finding] = []
    recommendation: str = ""


class ScamResult(BaseModel):
    safety: Safety
    points: int = 0
    reasons: list[str] = []
