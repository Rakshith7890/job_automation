"""Reads every enabled source, keeps the relevant jobs, judges them and records them."""
from __future__ import annotations

import logging
import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from .analysis import enrich
from .config import Search, Settings, Source
from .http import Http, SourceError
from .matching import close_match, match
from .models import Job, Profile, utcnow
from .normalize import in_us, norm_company, slug
from .scam import check
from .sources import fetch
from .tracker import Tracker

log = logging.getLogger(__name__)
EXPAND = {"ml": "machine learning", "genai": "generative ai", "gen ai": "generative ai", "bi": "business intelligence", "swe": "software engineer", "sde": "software engineer",
          "developer": "engineer", "llms": "llm", "scientists": "scientist", "engineers": "engineer", "analysts": "analyst", "networking": "network", "networks": "network",
          "technicians": "technician", "administrators": "administrator", "sysadmin": "systems administrator", "system administrator": "systems administrator"}
# Words that may sit inside a role's name without changing the job, as in "Data Platform Engineer"
INSIDE = "platform|software|infrastructure|pipeline|warehouse|ops|operations|product|solutions|research|applied|and|ai|machine learning"


def role_of(title: str, roles: list[str]) -> str | None:
    """The most specific target role that the title names. The words must belong together: a "Data Center
    Electrical Engineer" is not a data engineer."""
    text = slug(title).replace("+", "")
    for k, v in EXPAND.items():
        text = re.sub(rf"\b{k}\b", v, text)
    hits = [r for r in roles if re.search(r"\b" + rf"(?: (?:{INSIDE}))? ".join(map(re.escape, slug(r).split())) + r"\b", text)]
    return max(hits, key=lambda r: len(r.split()), default=None)


def wrong_level(title: str, s: Search) -> bool:
    words = set(slug(title).replace("+", "").split())
    return any(set(slug(w).split()) <= words for w in s.exclude_title_words)


GERMAN = re.compile(r"\(\s*(?:[mfwdx]|all genders)(?:\s*/\s*(?:[mfwdx]|gn|div))+\s*\)|\(all genders\)", re.I)  # how job titles are written there


def why_skip(j: Job, s: Search, now: datetime | None = None) -> str | None:
    now = now or utcnow()
    if not role_of(j.title, s.target_roles + s.other_roles):
        return "role"
    if wrong_level(j.title, s):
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
        # Arbeitnow lists European jobs, often by town alone
        if us is None and (GERMAN.search(j.title) or j.source == "arbeitnow"):
            us = False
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


def _read_all(st: Settings, sources: list[Source], http: Http | None) -> dict[str, list[Job] | SourceError]:
    """Reads different sites side by side. Sources on the same site take turns, so no site gets more requests than before."""
    roles = st.search.target_roles + st.search.other_roles
    sites: dict[str, list[Source]] = {}
    for s in sources:
        sites.setdefault(s.host or s.type, []).append(s)

    def site(group: list[Source]) -> dict[str, list[Job] | SourceError]:
        client, out = http or Http(), {}
        for src in group:
            try:
                out[src.label] = fetch(client, src, lambda title: bool(role_of(title, roles)) and not wrong_level(title, st.search))
            except SourceError as e:
                out[src.label] = e
        return out

    got: dict[str, list[Job] | SourceError] = {}
    if sites:
        with ThreadPoolExecutor(min(8, len(sites))) as pool:
            for part in pool.map(site, sites.values()):
                got |= part
    return got


def discover(st: Settings, sources: list[Source], profile: Profile, tr: Tracker, http: Http | None = None) -> RunReport:
    rep = RunReport()
    kept_ids: set[int] = set()
    due = []
    for src in (s for s in sources if s.enabled):
        last = tr.meta(f"read:{src.label}")
        if last and src.min_hours_between_runs and utcnow() - datetime.fromisoformat(last) < timedelta(hours=src.min_hours_between_runs):
            rep.resting.append(src.label)
            continue
        due.append(src)
    got = _read_all(st, due, http)
    for src in due:
        jobs = got[src.label]
        if isinstance(jobs, SourceError):
            rep.failed[src.label] = str(jobs)
            log.warning("%s: %s", src.label, jobs)
            continue
        tr.set_meta(f"read:{src.label}", utcnow().isoformat())
        rep.read += len(jobs)
        for j in jobs:
            if why := why_skip(j, st.search):
                rep.skipped[why] = rep.skipped.get(why, 0) + 1
                continue
            if not role_of(j.title, st.search.target_roles):
                a = enrich(j)
                if not close_match(match(j, a, profile, st.matching), a, profile, st.matching):
                    rep.skipped["not close enough"] = rep.skipped.get("not close enough", 0) + 1
                    continue
            jid, new = record(j, profile, st, tr)
            kept_ids.add(jid)
            if new:
                rep.new.append(jid)
    rep.kept = len(kept_ids)
    return rep
