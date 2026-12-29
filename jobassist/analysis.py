"""Reads a job description into structured requirements, keeping the words that prove each one."""
from __future__ import annotations

import re

from .models import Job, JobAnalysis
from .skills import SOFT, find_skills

HEAD = [
    ("preferred", r"preferred|nice[- ]to[- ]have|bonus|\bplus(?:es)?\b|desired|ideally|stand out|extra credit|good to have"),
    ("required", r"requirement|required|qualification|must[- ]have|what (?:you|we).{0,6}(?:need|look|bring)|who you are|you have|you.ll bring|about you|skills|experience|looking for|you might be"),
    ("duties", r"responsibilit|what you.ll do|what you will do|you will|the role|duties|day[- ]to[- ]day|your impact|in this role"),
    ("other", r"about (?:us|the company|the team)|benefit|perks|compensation|pay|salary|equal opportunit|eeo|who we are|our (?:mission|values)|privacy|how to apply|disclaimer|accommodation"),
]


def _heading(line: str) -> str | None:
    if re.match(r"[-•·*]\s", line):  # a list item is never a heading
        return None
    bare = line.strip(" :*#-•").strip()
    if not bare or len(bare) > 70 or bare.endswith((".", ",", ";")) or len(bare.split()) > 9:
        return None
    if not (line.rstrip().endswith(":") or bare[0].isupper()):
        return None
    if re.search(r"\d|\byears?\b", bare):
        return None
    if find_skills(bare) and not line.rstrip().endswith(":"):
        return None
    for name, pat in HEAD:
        if re.search(pat, bare, re.I):
            return name
    return None


PREF_LINE = re.compile(r"\b(preferred|nice to have|a plus|is a bonus|bonus points|ideally|desirable|desired)\b", re.I)
REQ_LINE = re.compile(r"\b(must|required|requires|minimum|at least|need to have)\b", re.I)

YEARS = re.compile(
    r"(?P<a>\d{1,2})(?:\.\d)?\s*\+?\s*(?:(?:-|–|—|to)\s*(?P<b>\d{1,2})\s*\+?\s*)?(?:years?|yrs?)\b", re.I)
WORD_NUM = {w: str(i) for i, w in enumerate("zero one two three four five six seven eight nine ten".split())}


def _years(line: str) -> tuple[float, float | None] | None:
    s = re.sub(rf"\b({'|'.join(WORD_NUM)})\b(?=\s*(?:\(\d+\)\s*)?(?:\+|-|–|to|years?|yrs?))", lambda m: WORD_NUM[m[1].lower()], line, flags=re.I)
    s = re.sub(r"(\d+)\s*\(\d+\)", r"\1", s)
    best = None
    for m in YEARS.finditer(s):
        around = s[max(0, m.start() - 50): m.end() + 70].lower()
        if not re.search(r"experience|background|working|building|developing|professional|industry|hands-on|in a |work", around):
            continue
        if re.search(r"\b(for (?:over|more than|the (?:past|last))|we have|our company|founded|vest\w*|years old|years of age|over the (?:past|last|next))\b", s[max(0, m.start() - 40): m.end() + 20].lower()):
            continue
        a, b = float(m["a"]), float(m["b"]) if m["b"] else None
        if a <= 20 and (best is None or a > best[0]):
            best = (a, b)
    return best


DEG = [(4, r"\bph\.?\s?d\b|\bdoctora(?:te|l)\b"), (3, r"\bmaster(?:'|’)?s?\b(?! data)|\bm\.?s\.?c?\b(?=[ ,/)]|$)|\bmba\b"),
       (2, r"\bbachelor(?:'|’)?s?\b|\bb\.?s\.?c?\b(?=[ ,/)]|$)|\bb\.?a\.?\b(?=[ ,/)]|$)|\bundergraduate degree\b|\bcollege degree\b|\b4-year degree\b"),
       (1, r"\bassociate(?:'|’)?s degree\b")]


def _degree(line: str) -> int:
    """The lowest degree the line accepts, because "Bachelor's or Master's" needs only the first."""
    found = [lvl for lvl, pat in DEG if re.search(pat, line, re.I)]
    if not found or not re.search(r"degree|phd|ph\.d|bachelor|master|doctor|b\.?s\b|m\.?s\b|field|mba", line, re.I):
        return 0
    return min(found)


NEG = re.compile(r"\b(not|no|never|without|isn.t|doesn.t|don.t)\b", re.I)


def _authorization(sentences: list[str], a: JobAnalysis) -> None:
    for s in sentences:
        low = s.lower()
        if "sponsor" in low:
            refuses = re.search(
                r"(?:not|unable|cannot|can.t|won.t|don.t|doesn.t|no)\b[^.]{0,60}\bsponsor|sponsorship[^.]{0,40}\b(?:not|unavailable)\b|without[^.]{0,60}sponsor", low)
            conditional = re.search(r"\b(do you|will you|are you)\b", low)
            if refuses and not conditional and not re.search(r"not (?:a problem|an issue)|no (?:limit|issue)", low):
                a.no_sponsorship = a.no_sponsorship or s
            elif re.search(r"\b(?:we|do|does|will|can|able to|offer|provide|available)\b[^.]{0,40}sponsor|sponsorship[^.]{0,30}available", low) and not refuses and not conditional:
                a.offers_sponsorship = a.offers_sponsorship or s
        if re.search(r"\b(?:u\.?s\.?|united states)\s+citizen", low) and re.search(r"\b(must|require[sd]?|only|need)\b", low):
            open_to_others = re.search(r"permanent resident|green card|lawful|asylee|refugee|or (?:be )?(?:otherwise )?authorized", low)
            if not open_to_others and not re.search(r"(?:not|n.t)\s+(?:be\s+)?(?:required|require|need)|regardless", low):
                a.citizenship = a.citizenship or s
        if re.search(r"\b(?:security |secret |ts/sci |top secret |active )+clearance\b|\bts/sci\b", low):
            if re.search(r"\b(must|require[sd]?|active|current|hold|possess)\b", low) and not NEG.search(low) and not PREF_LINE.search(low) \
                    and not re.search(r"ability to obtain|able to obtain|eligible (?:to|for)", low):
                a.clearance = a.clearance or s


COMP = {"Communication": "communication", "Stakeholder Management": "working with other teams", "Leadership": "leadership", "Problem Solving": "problem solving", "Agile": "agile delivery"}


def analyze(description: str, title: str = "") -> JobAnalysis:
    a = JobAnalysis()
    section = "none"
    req: list[str] = []
    pref: list[str] = []
    seen: list[str] = []
    years: list[tuple[int, float, float | None, str]] = []
    degrees: list[tuple[bool, int, str]] = []
    for line in description.splitlines():
        line = line.strip()
        if not line:
            continue
        if h := _heading(line):
            section = h
            continue
        if section == "other" and not REQ_LINE.search(line):
            continue
        is_pref = section == "preferred" or bool(PREF_LINE.search(line))
        is_req = not is_pref and (section == "required" or bool(REQ_LINE.search(line)))
        skills = find_skills(line)
        (pref if is_pref else req if is_req else seen).extend(skills)
        if y := _years(line):
            if not is_pref:
                years.append((0 if is_req else 1, *y, line))
        if d := _degree(line):
            degrees.append((is_req and not re.search(r"or (?:equivalent|related) (?:practical |work |professional )?experience|equivalent experience", line, re.I), d if not is_pref else 0, line))
        body = line.lstrip("•-*· ")
        if section == "duties" and len(body) > 25:
            a.responsibilities.append(body)
        if re.search(r"\b(improve|increase|reduce|drive|enable|grow|optimi[sz]e|deliver)\b", body, re.I) and section in ("duties", "none") and len(body) < 260:
            a.objectives.append(body)

    def uniq(xs, drop=()):
        return [x for x in dict.fromkeys(xs) if x not in drop and x not in SOFT]

    a.required_skills = uniq(req)
    a.preferred_skills = uniq(pref, a.required_skills)
    a.mentioned_skills = uniq(seen + find_skills(title), a.required_skills + a.preferred_skills)
    a.competencies = [COMP[s] for s in dict.fromkeys(req + pref + seen) if s in COMP]
    a.responsibilities, a.objectives = a.responsibilities[:12], a.objectives[:5]
    if years:
        best = min(y[0] for y in years)
        # Several stated minimums ("5 years in data, 3 with SQL"): the largest one is what binds.
        # Alternatives per degree ("5 years with a BS, 2 with an MS") are read as the smallest.
        pool = [y for y in years if y[0] == best]
        alt = [y for y in pool if _degree(y[3])]
        pick = min(alt, key=lambda y: y[1]) if len(alt) > 1 else max(pool, key=lambda y: y[1])
        a.min_years, a.max_years, a.years_evidence, a.years_verified = pick[1], pick[2], pick[3], best == 0
    stated = [d for d in degrees if d[1]]
    if stated:
        firm = [d for d in stated if d[0]] or stated
        pick = min(firm, key=lambda d: d[1])
        a.degree_verified, a.degree, a.degree_evidence = pick
    _authorization(re.split(r"(?<=[a-z\d)][.!?;])\s+|\n", description), a)
    return a


def enrich(job: Job) -> JobAnalysis:
    """Analyses a job and stores the parts that the tracker keeps."""
    a = analyze(job.description, job.title)
    job.required_skills, job.preferred_skills = a.required_skills, a.preferred_skills
    if a.min_years is not None:
        job.experience_text = f"{a.min_years:g}" + (f" to {a.max_years:g}" if a.max_years else "+") + " years"
    job.work_authorization = " | ".join(x for x in (a.citizenship, a.clearance, a.no_sponsorship, a.offers_sponsorship) if x)[:600]
    return a
