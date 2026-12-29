"""Reads every enabled source, keeps the relevant jobs, judges them and records them."""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from .analysis import enrich
from .config import Search, Settings, Source
from .http import Http, SourceError
from .matching import match
from .models import Job, Profile, utcnow
from .normalize import in_us, norm_company, slug
from .scam import check
from .sources import fetch
from .tracker import Tracker

log = logging.getLogger(__name__)
EXPAND = {"ml": "machine learning", "ai": "ai artificial intelligence", "genai": "generative ai", "bi": "business intelligence", "swe": "software engineer",
          "sde": "software engineer", "developer": "developer engineer", "llms": "llm", "scientists": "scientist", "engineers": "engineer", "analysts": "analyst"}


def _words(s: str) -> set[str]:
    return {x for w in slug(s).split() for x in EXPAND.get(w, w).split()} | set(slug(s).split())


def role_of(title: str, roles: list[str]) -> str | None:
    """The target role whose every word is in the title, preferring the most specific one."""
    have = _words(title)
    hits = [r for r in roles if set(slug(r).split()) <= have]
    return max(hits, key=lambda r: len(r.split()), default=None)


def why_skip(j: Job, s: Search, now: datetime | None = None) -> str | None:
    now = now or utcnow()
    words = set(slug(j.title).split())
    if not role_of(j.title, s.target_roles):
        return "role"
    if any(set(slug(w).split()) <= words for w in s.exclude_title_words):
        return "level"
    company = norm_company(j.company)
    if s.target_companies and company not in {norm_company(c) for c in s.target_companies}:
        return "company"
    if company in {norm_company(c) for c in s.exclude_companies}:
        return "company"
    if j.employment_type and s.employment_types and j.employment_type not in s.employment_types:
        return "employment type"
    if s.us_only:
        us = in_us(j.location)
        if us is False or (us is None and not s.keep_unknown_location):
            return "location"
    if j.posted_at is None:
        return None if s.keep_undated else "date"
    return "date" if now - j.posted_at > timedelta(days=s.max_age_days) else None


@dataclass
class RunReport:
    read: int = 0
    kept: int = 0
    new: list[int] = field(default_factory=list)
    skipped: dict[str, int] = field(default_factory=dict)
    failed: dict[str, str] = field(default_factory=dict)
    resting: list[str] = field(default_factory=list)

    def summary(self) -> str:
        s = f"Read {self.read} postings, kept {self.kept}, {len(self.new)} of them new."
        if self.skipped:
            s += " Left out: " + ", ".join(f"{n} by {k}" for k, n in sorted(self.skipped.items(), key=lambda x: -x[1])) + "."
        for k, v in self.failed.items():
            s += f"\n  Could not read {k}: {v}"
        for k in self.resting:
            s += f"\n  {k} was read recently and is resting"
        return s


def record(job: Job, profile: Profile, st: Settings, tr: Tracker) -> tuple[int, bool]:
    a = enrich(job)
    return tr.upsert(job, match(job, a, profile, st.matching), check(job))


def discover(st: Settings, sources: list[Source], profile: Profile, tr: Tracker, http: Http | None = None) -> RunReport:
    http, rep = http or Http(), RunReport()
    kept_ids: set[int] = set()
    for src in (s for s in sources if s.enabled):
        last = tr.meta(f"read:{src.label}")
        if last and src.min_hours_between_runs and utcnow() - datetime.fromisoformat(last) < timedelta(hours=src.min_hours_between_runs):
            rep.resting.append(src.label)
            continue
        try:
            jobs = fetch(http, src)
        except SourceError as e:
            rep.failed[src.label] = str(e)
            log.warning("%s: %s", src.label, e)
            continue
        tr.set_meta(f"read:{src.label}", utcnow().isoformat())
        rep.read += len(jobs)
        for j in jobs:
            if why := why_skip(j, st.search):
                rep.skipped[why] = rep.skipped.get(why, 0) + 1
                continue
            jid, new = record(j, profile, st, tr)
            kept_ids.add(jid)
            if new:
                rep.new.append(jid)
    rep.kept = len(kept_ids)
    return rep
