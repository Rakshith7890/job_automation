"""Scores a job against the profile. Hard blockers are decided separately from the score."""
from __future__ import annotations

from .config import Matching
from .models import DEGREES, Finding, Job, JobAnalysis, MatchResult, Profile
from .normalize import in_us, slug
from .skills import canonical, find_skills

DEG_NAME = {v: k for k, v in DEGREES.items()} | {4: "PhD"}


SURE = 1.5      # how many skills' worth of doubt every score starts with
FEW_SKILLS = 3  # below this, a job can't be called a strong match


class Candidate:
    """The profile's skills, with where each one is evidenced."""

    def __init__(self, p: Profile):
        self.p = p
        # A heading you chose, such as "Generative AI", counts as a skill when it names one
        self.listed = {canonical(s) for k, v in p.skills.items() for s in [*v, *find_skills(k)]}
        self.at_work = {canonical(s) for e in p.experience for a in e.achievements for s in [*a.skills, *find_skills(a.text)]}
        self.projects = {pr.name: {canonical(s) for s in [*pr.stack, *(x for a in pr.achievements for x in [*a.skills, *find_skills(a.text)])]} for pr in p.projects}
        # Teaching and other roles that don't count as professional are left out of claims about professional work
        self.professional = {canonical(s) for e in p.experience if e.counts_as_professional for a in e.achievements for s in [*a.skills, *find_skills(a.text)]}
        self.all = self.listed | self.at_work | set().union(*self.projects.values(), set())
        self.studied = {canonical(s) for s in [*p.studied, *(x for d in p.education for c in d.coursework for x in find_skills(c))]} - self.listed - self.at_work
        self.all |= self.studied


def eligibility(a: JobAnalysis, job: Job, p: Profile, cfg: Matching) -> tuple[list[Finding], list[str]]:
    """Blockers are only things the posting states and the profile contradicts. The rest is for you to check."""
    blockers, check = [], []
    w = p.work_authorization

    def stated(text, evidence):
        blockers.append(Finding(text=text, evidence=evidence[:300], verified=True))

    if a.citizenship:
        if w.us_citizen is False:
            stated("Requires US citizenship", a.citizenship)
        elif w.us_citizen is None:
            check.append("It asks for US citizenship, and your profile doesn't say")
    if a.clearance:
        if w.security_clearance is False:
            stated("Requires a security clearance you don't hold", a.clearance)
        elif w.security_clearance is None:
            check.append("It asks for a security clearance, and your profile doesn't say")
    elif a.clearance_later and not w.us_citizen:
        check.append("You would need to be eligible for a US clearance, which normally requires citizenship")
    if a.us_person and w.us_citizen is not True and w.permanent_resident is not True:
        if w.us_citizen is False and w.permanent_resident is False:
            stated("Open only to US citizens and permanent residents", a.us_person)
        else:
            check.append("It is open only to US citizens and permanent residents, and your profile doesn't say")
    elif a.export_license and w.us_citizen is not True and w.permanent_resident is not True:
        check.append("Export rules apply, so the employer may need a license to hire you")
    if a.no_student_permit and w.student_authorization:
        stated("Does not accept student work authorization such as OPT", a.no_student_permit)
    if a.no_sponsorship:
        if w.requires_sponsorship and a.never_sponsorship:
            stated("Does not sponsor visas now or later, and you will need sponsorship", a.never_sponsorship)
        elif w.requires_sponsorship and w.can_start_without_sponsorship():
            check.append(f"It doesn't sponsor visas. You can work without that until {w.authorized_until}, so ask whether it would sponsor you later")
        elif w.requires_sponsorship:
            stated("Does not sponsor visas, and you need sponsorship", a.no_sponsorship)
        elif w.requires_sponsorship is None:
            check.append("It does not sponsor visas, and your profile doesn't say whether you need that")
    elif w.requires_sponsorship and not a.offers_sponsorship:
        check.append("It doesn't say whether it sponsors visas")
    yrs = p.years()
    limit = cfg.max_required_years
    if a.min_years is not None and limit is not None and a.min_years > limit:
        if a.years_verified:
            stated(f"Requires {a.min_years:g}+ years, and your limit is {limit:g}", a.years_evidence)
        else:
            check.append(f"It mentions {a.min_years:g}+ years, above your limit of {limit:g}. Skip it unless that is only a preference")
    elif a.min_years is not None and a.min_years - yrs > cfg.max_experience_gap_years:
        if a.years_verified:
            stated(f"Requires {a.min_years:g}+ years and you have {yrs:g}", a.years_evidence)
        else:
            check.append(f"It mentions {a.min_years:g}+ years and you have {yrs:g}")
    if a.degree == 4 and p.degree_level() < 4:
        if a.degree_verified:
            stated("Requires a PhD", a.degree_evidence)
        else:
            check.append("It mentions a PhD, or equal experience")
    if in_us(job.location) is None:
        check.append(f"The location ({job.location or 'not given'}) doesn't say whether US applicants are accepted")
    return blockers, check


def _share(have: set[str], want: list[str], half: set[str] = frozenset()) -> float:
    return sum(0.5 if s in half else 1 for s in want if s in have) / len(want) if want else 0.0


def match(job: Job, a: JobAnalysis, p: Profile, cfg: Matching) -> MatchResult:
    c = Candidate(p)
    reasons: list[str] = []
    missing: list[Finding] = []

    # Skills: the required ones carry most of the weight
    extra = a.preferred_skills + a.mentioned_skills
    if a.required_skills and extra:
        skills = 0.75 * _share(c.all, a.required_skills, c.studied) + 0.25 * _share(c.all, extra, c.studied)
    elif a.all_skills:
        skills = _share(c.all, a.all_skills, c.studied)
    else:
        skills = 0.5
        reasons.append("The posting names no recognisable skills, so the skill score is a neutral guess")
    # Two matching skills out of two prove less than ten out of ten, so short lists are pulled towards the middle
    n = len(a.all_skills)
    skills = (skills * n + 0.5 * SURE) / (n + SURE)
    have = [s for s in a.all_skills if s in c.all]
    if studied := [s for s in have if s in c.studied]:
        reasons.append(f"You know these from courses or labs, so they count half: {', '.join(studied[:8])}")
    if have:
        reasons.append(f"You have {len(have)} of the {len(a.all_skills)} skills it names: {', '.join(have[:8])}")
    missing += [Finding(text=s, evidence="required", verified=True) for s in a.required_skills if s not in c.all]
    missing += [Finding(text=s, evidence="preferred") for s in a.preferred_skills if s not in c.all]

    # Experience: years, whether the skills were used at work, and the industry
    yrs = p.years()
    if a.min_years is None:
        fit = 0.8
        reasons.append("It states no minimum experience")
    elif yrs >= a.min_years:
        over = yrs - (a.max_years or a.min_years + 5)
        fit = 1.0 if over <= 1 else max(0.6, 1 - over * 0.1)
        reasons.append(f"Your {yrs:g} years meet its {a.min_years:g}+ year minimum")
    else:
        fit = max(0.0, 1 - (a.min_years - yrs) / max(a.min_years, 1))
        missing.append(Finding(text=f"{a.min_years:g}+ years of experience (you have {yrs:g})", evidence=a.years_evidence[:200], verified=a.years_verified))
    used = _share(c.at_work, a.all_skills) if a.all_skills else 0.5
    text = slug(job.description)
    industry = [e.industry for e in p.experience if e.industry and slug(e.industry) in text]
    if industry:
        reasons.append(f"Your {industry[0]} experience is relevant")
    experience = 0.6 * fit + 0.3 * min(1, used * 1.5) + (0.1 if industry else 0.05)

    # Education
    level = p.degree_level()
    if not a.degree:
        education = 1.0 if level >= 2 else 0.7
    elif level >= a.degree:
        education = 1.0
        reasons.append(f"Your degree meets its {DEG_NAME[a.degree]} requirement")
    else:
        education = 0.5 if level == a.degree - 1 else 0.2
        missing.append(Finding(text=f"{DEG_NAME[a.degree]} degree", evidence=a.degree_evidence[:200], verified=a.degree_verified))

    # Projects: how much of the job your three closest ones cover together
    if a.all_skills and c.projects:
        ranked = sorted(c.projects.items(), key=lambda kv: -len(kv[1] & set(a.all_skills)))[:3]
        covered = set().union(*(v for _, v in ranked)) & set(a.all_skills)
        projects = (min(1.0, len(covered) / min(n, 6)) * n + 0.5 * SURE) / (n + SURE)
        if ranked[0][1] & set(a.all_skills):
            reasons.append(f"Closest project: {ranked[0][0]}")
    else:
        projects = 0.5 if c.projects else 0.0

    # Preferences
    pr = p.preferences
    checks = []
    if job.workplace:
        checks.append(1.0 if job.workplace in pr.workplace else 0.0)
    if job.workplace == "remote":
        checks.append(1.0)
    elif job.location and pr.locations:
        near = any(slug(x.split(",")[0]) in slug(job.location) for x in pr.locations)
        checks.append(1.0 if near else 0.8 if pr.willing_to_relocate else 0.3 if pr.willing_to_relocate is None else 0.0)
        if near:
            reasons.append("It is in a place you prefer")
    elif not pr.locations and pr.willing_to_relocate:
        checks.append(1.0)  # anywhere is fine
    if pr.minimum_salary and job.salary_max and job.salary_interval in ("year", ""):
        ok = job.salary_max >= pr.minimum_salary
        checks.append(1.0 if ok else 0.0)
        if not ok:
            reasons.append("Its pay is below your minimum")
    preferences = sum(checks) / len(checks) if checks else 0.6

    parts = {k: round(v, 3) for k, v in dict(skills=skills, experience=experience, education=education, projects=projects, preferences=preferences).items()}
    weights = cfg.weights.model_dump()
    score = round(sum(parts[k] * weights[k] for k in parts), 1)
    if cfg.no_sponsorship_penalty and a.no_sponsorship and p.work_authorization.requires_sponsorship:
        score = round(max(0.0, score - cfg.no_sponsorship_penalty), 1)
        reasons.append("It says it won't sponsor visas, so it ranks lower")
    blockers, check = eligibility(a, job, p, cfg)
    if blockers:
        category, rec = "Ineligible", "Skip it: " + "; ".join(b.text for b in blockers)
    elif score >= cfg.strong and n < FEW_SKILLS:
        category, rec = "Good match", "Read it first: it names too few skills to be sure of the match"
    elif score >= cfg.strong:
        category, rec = "Strong match", "Prioritise this one"
    elif score >= cfg.good:
        category, rec = "Good match", "Worth applying"
    elif score >= cfg.moderate:
        category, rec = "Moderate match", "Apply if you have time"
    else:
        category, rec = "Low match", "Probably not worth your time"
    return MatchResult(score=score, category=category, parts=parts, weights=weights, eligible=not blockers,
                       blockers=blockers, check_yourself=check, reasons=reasons, missing=missing, recommendation=rec)


def close_match(r: MatchResult, a: JobAnalysis, p: Profile, cfg: Matching) -> bool:
    """The bar for roles outside the main search: eligible, a good score, and most of the technical skills are yours.

    If the posting asks for a year or more of experience, half of its skills must be ones you used at work, not only in courses or projects.
    """
    c = Candidate(p)
    if (a.min_years or 0) >= 1 and _share(c.professional, a.all_skills) < 0.5:
        return False
    hits = _share(c.all, a.all_skills, c.studied) * len(a.all_skills)
    return r.eligible and r.score >= cfg.good and hits >= 4 and hits >= 0.6 * len(a.all_skills)
