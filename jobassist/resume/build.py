"""Chooses the most relevant true facts for a job, and typesets them."""
from __future__ import annotations

import re
import unicodedata
from datetime import datetime
from pathlib import Path

import jinja2
from pydantic import BaseModel

from ..config import Settings
from ..facts import unsupported
from ..llm import reword
from ..matching import Candidate
from ..models import Achievement, Job, JobAnalysis, Profile
from ..normalize import slug
from ..skills import canonical, find_skills, mentions
from .pdf import ResumeError, compile_pdf, inspect_pdf

TEMPLATES = Path(__file__).resolve().parent.parent / "templates"


GROUPS_SHOWN = 5    # skill groups after the fifth appear only when the job names something in them
STUDIED_SHOWN = 8  # keeps the coursework line from crowding out the work


class ResumeResult(BaseModel):
    tex: str
    pdf: bytes
    pages: int
    asked: list[str]        # skills the job names
    shown: list[str]        # of those, the ones on this resume
    not_yours: list[str]    # of those, the ones your profile doesn't have
    warnings: list[str] = []

    @property
    def coverage(self) -> float | None:
        return len(self.shown) / len(self.asked) if self.asked else None

    def report(self) -> dict:
        return {"pages": self.pages, "asked": self.asked, "shown": self.shown, "not_yours": self.not_yours,
                "coverage": round(self.coverage, 2) if self.coverage is not None else None, "warnings": self.warnings}


TEX = {"\\": r"\textbackslash{}", "&": r"\&", "%": r"\%", "$": r"\$", "#": r"\#", "_": r"\_", "{": r"\{", "}": r"\}", "~": r"\textasciitilde{}",
       "^": r"\textasciicircum{}", "<": r"\textless{}", ">": r"\textgreater{}", "|": r"\textbar{}", '"': "''"}
PLAIN = {"\u2018": "'", "\u2019": "'", "\u201c": '"', "\u201d": '"', "\u2013": "-", "\u2014": "-", "\u2212": "-", "\u2022": "-", "\u2026": "...", "\u00a0": " ", "\u2192": "to", "\u2265": ">=", "\u2264": "<=", "\u200b": ""}


def plain(s: str) -> str:
    s = "".join(PLAIN.get(c, c) for c in unicodedata.normalize("NFC", s))
    out = []
    for c in " ".join(s.split()):
        if ord(c) > 0x17F:  # beyond the accented letters this font has
            c2 = unicodedata.normalize("NFKD", c).encode("ascii", "ignore").decode()
            if not c2:
                raise ResumeError(f"The resume font can't show the character {c!r}. Please replace it in your profile.")
            c = c2
        out.append(c)
    return "".join(out)


def tex(s: str) -> str:
    return "".join(TEX.get(c, c) for c in plain(s))


def _month(v: str | None) -> str:
    return datetime.strptime(v, "%Y-%m").strftime("%b %Y") if v else "Present"


def _weights(a: JobAnalysis) -> dict[str, float]:
    return {**{s: 1 for s in a.mentioned_skills}, **{s: 2 for s in a.preferred_skills}, **{s: 3 for s in a.required_skills}}


def _value(x: Achievement, w: dict[str, float]) -> float:
    skills = {canonical(s) for s in x.skills} | set(find_skills(x.text))
    return sum(w.get(s, 0) for s in skills) + (0.5 if re.search(r"\d", x.text) else 0)


def _best(items: list[Achievement], w: dict[str, float], n: int) -> list[Achievement]:
    """Each pick favours skills the earlier ones didn't show, so three lines don't all prove the same thing."""
    left, out, shown = list(items), [], set()
    while left and len(out) < n:
        pick = max(left, key=lambda x: (x.always, _value(x, {s: v * (0.3 if s in shown else 1) for s, v in w.items()})))
        left.remove(pick)
        out.append(pick)
        shown |= {canonical(s) for s in pick.skills} | set(find_skills(pick.text))
    return out


def _order(chosen: list[Achievement], original: list[Achievement]) -> list[Achievement]:
    """The most relevant line first, then the order you wrote them in, which is usually the strongest first."""
    at = {id(x): i for i, x in enumerate(original)}
    by_text = {x.text: i for i, x in enumerate(original)}
    return chosen[:1] + sorted(chosen[1:], key=lambda x: at.get(id(x), by_text.get(x.text, len(original))))


def _list(xs: list[str]) -> str:
    return xs[0] if len(xs) == 1 else ", ".join(xs[:-1]) + " and " + xs[-1]


def summary(p: Profile, a: JobAnalysis) -> str:
    c, yrs = Candidate(p), int(p.years())
    s = p.headline.strip().rstrip(".")
    if yrs >= 1:
        s += f" with {yrs}+ {'year' if yrs == 1 else 'years'} of professional experience"
    done_at_work = c.professional if yrs >= 1 else c.at_work
    top = [x for x in a.all_skills if x in done_at_work][:4]
    other = [x for x in a.all_skills if x in c.all - done_at_work - c.studied][:4]
    if top:
        s += (" in " if yrs >= 1 else " skilled in ") + _list(top)
    elif other:
        s += (", also skilled in " if yrs >= 1 else " skilled in ") + _list(other)
    s += "."
    if known := [x for x in a.all_skills if x in c.studied][:4]:
        s += f" Coursework and lab knowledge of {_list(known)}."
    done = [e for e in p.education if e.completed]
    if done:
        s += f" Holds {'an' if done[0].title[0] in 'AEFHILMNORSX' and done[0].title[1:2] in '.S' else 'a'} {done[0].title}."
    ind = list(dict.fromkeys(e.industry for e in p.experience if e.industry))
    if ind:
        s += f" Has worked in {_list(ind[:3])}."
    return s


class _Plan:
    """What goes on the page. `shrink` removes the least relevant item until it fits."""

    def __init__(self, p: Profile, a: JobAnalysis, st: Settings, client=None, title: str = ""):
        w = _weights(a)
        self.w = w
        self.jobs = [(e, _best(e.achievements, w, st.resume.bullets_per_job)) for e in sorted(p.experience, key=lambda e: e.start, reverse=True)]
        # Projects marked for this title come first, unmarked ones next, and ones marked for other titles last
        place = {x.name: 1 if not x.highlight_for else 0 if any(slug(t) in slug(title) for t in x.highlight_for) else 2 for x in p.projects}
        ranked = sorted(p.projects, key=lambda x: (place[x.name], -(sum(_value(y, w) for y in x.achievements) + sum(w.get(canonical(s), 0) for s in x.stack))))
        chosen = ranked[: st.resume.projects]
        research = [x for x in chosen if x.kind == "research"]
        for extra in research[1:]:  # at most one research entry, beside the projects
            swap = next((x for x in ranked if x.kind == "project" and x not in chosen), None)
            if swap:
                chosen[chosen.index(extra)] = swap
        self.work = [(x, _best(x.achievements, w, st.resume.bullets_per_project)) for x in chosen]
        everything = [b for _, bs in self.jobs + self.work for b in bs]
        for old, new in zip(everything, reword(everything, a, st.llm, client)):
            old_list = next(bs for _, bs in self.jobs + self.work if any(b is old for b in bs))
            old_list[next(i for i, b in enumerate(old_list) if b is old)] = new

    def shrink(self) -> bool:
        for floor_jobs, floor_work in ((2, 1), (1, 1)):
            options = [(_value(bs[-1], self.w), bs) for x, bs in self.jobs if len(bs) > floor_jobs] + \
                      [(_value(bs[-1], self.w) - 1, bs) for x, bs in self.work if len(bs) > floor_work]
            if options:
                min(options, key=lambda o: o[0])[1].pop()
                return True
        if len(self.work) > 1:
            self.work.pop()
            return True
        return False


def _render(p: Profile, a: JobAnalysis, plan: _Plan, title: str = "", own_summary: str = "") -> tuple[str, list[str]]:
    env = jinja2.Environment(loader=jinja2.FileSystemLoader(TEMPLATES), block_start_string="((*", block_end_string="*))", variable_start_string="(((",
                             variable_end_string=")))", comment_start_string="((=", comment_end_string="=))", autoescape=False, undefined=jinja2.StrictUndefined)
    ct, asked = p.contact, set(a.all_skills)
    links = []
    for u in (ct.linkedin, ct.github, ct.website):
        if u:
            shown = re.sub(r"^https?://(www\.)?", "", u).rstrip("/")
            safe = re.sub(r"[{}\\\s]", "", u).replace("%", r"\%").replace("#", r"\#")
            links.append(rf"\href{{{safe}}}{{{tex(shown)}}}")
    place = ", ".join(x for x in (ct.city, ct.state) if x)
    contact = [tex(x) for x in (place, ct.phone, ct.email) if x] + links
    skills = [(tex(k), [tex(s) for s in sorted(v, key=lambda s: canonical(s) not in asked)]) for i, (k, v) in enumerate(p.skills.items())
              if v and (i < GROUPS_SHOWN or asked & {canonical(s) for s in v})]
    if p.studied:
        near = sorted(p.studied, key=lambda s: canonical(s) not in asked)
        skills.append((tex("Coursework and Labs"), [tex(s) for s in near[:STUDIED_SHOWN]]))
    words = set(find_skills(" ".join([title, *a.all_skills])))
    summ = " ".join(own_summary.split()) or summary(p, a)
    bullets = [b.text for _, bs in plan.jobs + plan.work for b in bs]
    work = [(name, [dict(name=tex(x.name), stack=[tex(s) for s in x.stack], date=tex(x.date), bullets=[tex(b.text) for b in _order(bs, x.achievements)]) for x, bs in plan.work if x.kind == kind])
            for name, kind in (("Projects", "project"), ("Research", "research"))]
    out = env.get_template("resume.tex").render(
        title=tex(f"{ct.full_name} resume"), name=tex(ct.full_name), contact=contact, summary=tex(summ), skills=skills,
        jobs=[dict(title=tex(e.title), company=tex(e.company), location=tex(e.location), dates=tex(f"{_month(e.start)} - {_month(e.end)}"), bullets=[tex(b.text) for b in _order(bs, e.achievements)]) for e, bs in plan.jobs],
        work=[(n, x) for n, x in work if x],
        education=[dict(title=tex(e.title), school=tex(e.school), location=tex(e.location), gpa=tex(e.gpa), dates=tex(" - ".join(x for x in (e.start, e.end) if x) + ("" if e.completed else " (in progress)")),
                        courses=[tex(x) for x in sorted(e.coursework, key=lambda x: not words & set(find_skills(x)))]) for e in p.education],
        certifications=[tex(c) for c in p.certifications])
    must = [plain(x) for x in (ct.full_name, ct.email, summ, *bullets)]
    return out, must


def make_resume(p: Profile, job: Job, a: JobAnalysis, st: Settings, client=None, own_summary: str = "") -> ResumeResult:
    """`own_summary` replaces the generated one, and is checked against the profile like everything else. Raises ResumeError if the result is not good enough to save."""
    plan = _Plan(p, a, st, client, job.title)
    while True:
        source, must = _render(p, a, plan, job.title, own_summary)
        pdf, log = compile_pdf(source)
        info = inspect_pdf(pdf, log)
        if info.length <= st.resume.max_pages + 0.02:
            break
        # Bullets take one or two lines, so removing a third as many as overflowed lines never overshoots
        lines = sum(info.page_lines) * (info.length - st.resume.max_pages) / info.length
        steps = max(1, int(lines) // 3)
        if not any([plan.shrink() for _ in range(steps)]):
            raise ResumeError(f"Your profile doesn't fit on {st.resume.max_pages:g} pages. Shorten the skills list or remove an older job.")
    problems = info.problems(must)
    text = " ".join(must)
    if bad := unsupported(text, p):
        problems.append("it says something your profile doesn't: " + ", ".join(bad))
    if problems:
        raise ResumeError("The resume was not saved because " + "; ".join(problems))
    c = Candidate(p)
    asked = a.all_skills
    shown = [s for s in asked if s in c.all and mentions(info.text, s)]
    res = ResumeResult(tex=source, pdf=pdf, pages=info.pages, asked=asked, shown=shown, not_yours=[s for s in asked if s not in c.all])
    if not asked:
        res.warnings.append("The posting names no skills I recognise, so this is your general resume")
    elif res.coverage < st.resume.coverage_target:
        res.warnings.append(f"It covers {res.coverage:.0%} of the skills this job names, below your {st.resume.coverage_target:.0%} target. Nothing was added to raise it.")
    if a.required_skills and (gap := [s for s in a.required_skills if s in res.not_yours]):
        res.warnings.append("Required, but not in your profile: " + ", ".join(gap))
    return res


def file_stem(p: Profile, job: Job, jid: int, version: int) -> str:
    s = "_".join([p.contact.full_name, job.company[:30], job.title[:40]])
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()
    return re.sub(r"[^A-Za-z0-9]+", "_", s).strip("_") + f"_{jid}_v{version}"
