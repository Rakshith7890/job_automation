"""Checks that generated wording says nothing the profile does not."""
from __future__ import annotations

import re

from .matching import Candidate
from .models import Profile
from .skills import SOFT, canonical, find_skills

NUM = re.compile(r"\d[\d,]*(?:\.\d+)?")
WORDS = {w: str(n) for n, w in enumerate("zero one two three four five six seven eight nine ten eleven twelve".split())}


def numbers(text: str) -> set[str]:
    out = {m.replace(",", "").rstrip(".") for m in NUM.findall(text)}
    return out | {WORDS[w] for w in re.findall(r"[a-z]+", text.lower()) if w in WORDS and w != "one"}


def profile_text(p: Profile) -> str:
    bits = [p.headline, *p.certifications, *p.skills, *(s for v in p.skills.values() for s in v), *p.studied]
    for e in p.experience:
        bits += [e.title, e.company, e.location, e.industry, e.start, e.end or "", *(a.text for a in e.achievements)]
    for x in p.projects:
        bits += [x.name, x.date, *x.stack, *(a.text for a in x.achievements)]
    for d in p.education:
        bits += [d.title, d.field, d.school, d.location, d.start, d.end, d.gpa, *d.coursework]
    return "\n".join(bits)


def unsupported(text: str, p: Profile, about_job: str = "") -> list[str]:
    """Numbers and technologies in `text` that neither the profile nor the job's own title contains."""
    c = Candidate(p)
    y = p.years()
    ok_nums = numbers(profile_text(p)) | numbers(about_job) | {f"{y:g}", str(int(y))}
    ok_skills = c.all | set(find_skills(profile_text(p))) | set(find_skills(about_job)) | SOFT
    return sorted(f"the number {n}" for n in numbers(text) - ok_nums) + sorted(s for s in find_skills(text) if s not in ok_skills)


def faithful_rewrite(new: str, original: str, skills: list[str]) -> bool:
    """A rewording may not add a number, a technology, or much length, and may not drop a number."""
    allowed = set(find_skills(original)) | {canonical(s) for s in skills} | SOFT
    return bool(new.strip()) and numbers(new) == numbers(original) and set(find_skills(new)) <= allowed and len(new) <= len(original) * 1.35 + 20 and "\n" not in new.strip()
