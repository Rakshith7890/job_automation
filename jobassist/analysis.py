"""Reads a job description into structured requirements, keeping the words that prove each one."""
from __future__ import annotations

import re

from .models import Job, JobAnalysis
from .skills import SOFT, find_skills

HEAD = [
    ("preferred", r"strong candidates (?:may|might)|(?:not|n.t) (?:strictly )?required|added plus"),
    ("required", r"\b(?:thrive|good fit|great fit|right fit|love to hear from you|do well)\b.*\bif\b|background (?:might|may)|what we (?:require|value)|what you.ll (?:need|bring)"),
    ("other", r"what we offer|our (?:principles|benefits)|(?:to|how to) apply|how (?:and where )?we work|example|accommodation"),
    ("preferred", r"preferred|nice[- ]to[- ]have|bonus|\bplus(?:es)?\b|desired|ideally|stand out|extra credit|good to have"),
    ("required", r"at a minimum|minimum(?!.*(?:pay|salary))|requirement|required|qualification|must[- ]have|what (?:you|we).{0,6}(?:need|look|bring)|who you are|you have|you.ll bring|about you|skills|experience|looking for|you might be"),
    ("duties", r"responsibilit|what you.ll do|what you will do|you will|the role|duties|day[- ]to[- ]day|your impact|in this role"),
    ("other", r"about (?:us|the company|the team)|benefit|perks|compensation|pay|salary|equal opportunit|eeo|who we are|our (?:mission|values)|privacy|how to apply|disclaimer|accommodation"),
]


def _heading(line: str) -> str | None:
    if re.match(r"[-•·*]\s", line):  # a list item is never a heading
        return None
    bare = line.strip(" :*#-•").strip()
    if not bare or len(bare) > 90 or bare.endswith((".", ",", ";")) or len(bare.split()) > 14:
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
    return "none" if line.rstrip().endswith(":") else None


PREF_LINE = re.compile(r"\b(preferred|nice to have|a plus|is a bonus|bonus points|ideally|desirable|desired)\b", re.I)
# "5+ years, ideally with Go": what comes before the word is still required
ASIDE = re.compile(r"\b(?:ideally|preferably)\b", re.I)
REQ_LINE = re.compile(r"\b(must|required|requires|minimum|at least|need to have)\b", re.I)

YEARS = re.compile(
    r"(?P<a>\d{1,2})(?:\.\d)?\s*\+?\s*(?:(?:-|–|—|to)\s*(?P<b>\d{1,2})\s*\+?\s*)?(?:or more\s+)?(?:years?|yrs?)\b", re.I)
WORD_NUM = {w: str(i) for i, w in enumerate("zero one two three four five six seven eight nine ten".split())}


def _years_in(line: str) -> tuple[float, float | None] | None:
    s = re.sub(rf"\b({'|'.join(WORD_NUM)})\b(?=\s*(?:\(\d+\)\s*)?(?:\+|-|–|to|or more|years?|yrs?))|\b({'|'.join(WORD_NUM)})(?=\(\d+\))", lambda m: WORD_NUM[(m[1] or m[2]).lower()], line, flags=re.I)
    s = re.sub(r"(\d+)\s*\(\d+\)", r"\1", s)
    found = []
    for m in YEARS.finditer(s):
        around = s[max(0, m.start() - 50): m.end() + 140].lower()
        if not re.search(r"experience|background|working|building|developing|professional|industry|hands-on|in a |work|shipping|engineering|leading", around):
            continue
        if re.search(r"\b(for (?:over|more than|the (?:past|last))|we have|our company|founded|vest\w*|years old|years of age|over the (?:past|last|next))\b", s[max(0, m.start() - 40): m.end() + 20].lower()):
            continue
        a, b = float(m["a"]), float(m["b"]) if m["b"] else None
        if a <= 20:
            found.append((a, b))
    if not found:
        return None
    # "MS plus 6 years, or BS plus 8" offers a choice; "4 years in AI and 6 in software" asks for both
    return (min if len(found) > 1 and _degree(line) else max)(found, key=lambda f: f[0])


def _years(line: str) -> tuple[float, float | None, str] | None:
    """Reads long paragraphs one sentence at a time, so a team's history isn't taken for a requirement."""
    whole = len(line) < 220 or line.startswith("- ")
    parts = [line] if whole else re.split(r"(?<=[a-z\d)][.!?;])(?<!e\.g\.)(?<!i\.e\.)\s+", line)
    hits = [(*y, p) for p in parts if (y := _years_in(p)) and (whole or re.search(r"\b(you|your|candidates?|must|minimum|at least|requires?|required|qualif\w+)\b", p, re.I))]
    return max(hits, key=lambda h: h[0], default=None)


DEG = [(4, r"\bph\.?\s?d\b|\bdoctora(?:te|l)\b"), (3, r"\bmaster(?:'|’)?s?\b(?! data)|\bm\.?s\.?c?\b(?=[ ,/)]|$)|\bmba\b"),
       (2, r"\bbachelor(?:'|’)?s?\b|\bb\.?s\.?c?\b(?=[ ,/)]|$)|\bb\.?a\.?\b(?=[ ,/)]|$)|\bundergraduate degree\b|\bcollege degree\b|\b4-year degree\b"),
       (1, r"\bassociate(?:'|’)?s degree\b")]


def _degree(line: str) -> int:
    """The lowest degree the line accepts, because "Bachelor's or Master's" needs only the first."""
    found = [lvl for lvl, pat in DEG if re.search(pat, line, re.I)]
    if not found or not re.search(r"degree|phd|ph\.d|bachelor|master|doctor|b\.?s\b|m\.?s\b|field|mba", line, re.I):
        return 0
    return min(found)


VISA = re.compile(r"visa|immigra|h-?1b|work (?:authori|permit)|authori[sz]\w+ to work|green card|applicant|candidate|employment|future|(?:this|the) (?:role|position)|(?:unable|able|not|n.t|cannot|do|will) (?:to )?sponsor|sponsorship (?:is |will )?(?:not|un)")
STUDENT = re.compile(r"\b(?:OPT|CPT|F-?1)\b(?! codes?| coding)")
NEG = re.compile(r"\b(not|no|never|without|isn.t|doesn.t|don.t)\b", re.I)


OBTAIN = re.compile(r"(?:eligib\w+|willing\w*|abilit\w+|able)\b[^.]{0,40}?\b(?:obtain|for|get)\b")


def _authorization(sentences: list[str], a: JobAnalysis) -> None:
    for s in sentences:
        low = s.lower()
        # Most uses of the word are about executives and events, so it must be about working
        if "sponsor" in low and VISA.search(low):
            refuses = re.search(
                r"(?:not|unable|cannot|can.t|won.t|don.t|doesn.t|no)\b[^.]{0,60}\bsponsor|sponsorship[^.]{0,40}\b(?:not|unavailable)\b|without[^.]{0,60}sponsor", low)
            conditional = re.search(r"\b(do you|will you|are you)\b", low)
            if refuses and not conditional and not re.search(r"not (?:a problem|an issue)|no (?:limit|issue)|(?:every|all) (?:role|candidate|position)", low):
                a.no_sponsorship = a.no_sponsorship or s
                if re.search(r"\bfuture\b|\bat any (?:time|point)\b|\bever\b|\blater\b", low):
                    a.never_sponsorship = a.never_sponsorship or s
            elif re.search(r"\b(?:we|do|does|will|can|able to|offer|provide|available)\b[^.]{0,40}sponsor|sponsorship[^.]{0,30}available", low) and not refuses and not conditional:
                a.offers_sponsorship = a.offers_sponsorship or s
        if re.search(r"\b(?:u\.?s\.?|united states)\s+citizen", low) and re.search(r"\b(must|require[sd]?|only|need|restricted|limited)\b", low):
            residents = re.search(r"permanent resident|green card", low) and not re.search(r"authori[sz]ed to|visa holder|regardless|asylee", low)
            open_to_others = re.search(r"permanent resident|green card|lawful|asylee|refugee|or (?:be )?(?:otherwise )?authorized", low)
            if not open_to_others and not re.search(r"(?:not|n.t)\s+(?:be\s+)?(?:required|require|need)|regardless", low):
                a.citizenship = a.citizenship or s
            elif residents and re.search(r"\blicen[cs]", low):
                a.export_license = a.export_license or s
            elif residents and not NEG.search(low):
                a.us_person = a.us_person or s
        if re.search(r"\b(?:u\.?s\.?|united states) persons?\b", low) and re.search(r"\b(?:must|require[sd]?|only|are an?|restricted|status|verif\w+)\b", low) and not NEG.search(low):
            if re.search(r"\blicen[cs]", low):
                a.export_license = a.export_license or s
            else:
                a.us_person = a.us_person or s
        if STUDENT.search(s) and re.search(r"\b(?:no|not|unable|cannot|can.t|won.t|don.t)\b", low) and not re.search(r"\b(?:accepted|welcome|eligible|okay|ok)\b", low):
            a.no_student_permit = a.no_student_permit or s
        if re.search(r"\b(?:security |secret |ts/sci |top secret |active )+clearance\b|\bts/sci\b", low):
            if re.search(r"\b(must|require[sd]?|active|current|hold|possess)\b", low) and not NEG.search(low) and not PREF_LINE.search(low) \
                    and not (OBTAIN.search(low) and (re.search(r"\bor\b[^.]{0,60}" + OBTAIN.pattern, low) or not re.search(r"\b(?:active|current|hold|possess)\b", low))):
                a.clearance = a.clearance or s
            elif OBTAIN.search(low):
                a.clearance_later = a.clearance_later or s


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
        full, aside = line, ""
        if section != "preferred" and (cut := ASIDE.search(line)) and cut.start() > 15:
            line, aside = line[:cut.start()], line[cut.start():]
        is_pref = section == "preferred" or bool(PREF_LINE.search(line))
        is_req = not is_pref and (section == "required" or bool(REQ_LINE.search(line)))
        skills = find_skills(line)
        (pref if is_pref else req if is_req else seen).extend(skills)
        pref.extend(find_skills(aside))
        y = _years(line) or (_years(aside) if re.search(r"at least|minimum", aside, re.I) else None)
        if y and section != "preferred":
            # "7+ years of engineering - customer work is desirable": only the clause with the number counts
            clause = next((c for c in re.split(r"\s[-–—]\s|[;(]|\.\s", y[2]) if YEARS.search(c)), y[2])
            if not PREF_LINE.search(clause):
                is_req = section == "required" or bool(REQ_LINE.search(full))
                if _degree(line) and re.search(r"\bor\b(?: at least| a minimum of)? \d+\+? years", line, re.I):
                    is_req = False  # the years stand in for the degree, so a graduate may not need them
                years.append((0 if is_req else 1, y[0], y[1], y[2] if y[2] != line else full))
        if d := _degree(line):
            degrees.append((is_req and not re.search(r"(?:equivalent|related|comparable) (?:\w+ ){0,3}experience", line, re.I), d if not is_pref else 0, line))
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
    _authorization(re.split(r"(?<=[a-z\d)][.!?;])(?<!e\.g\.)(?<!i\.e\.)\s+|\n", description), a)
    return a


def enrich(job: Job) -> JobAnalysis:
    """Analyses a job and stores the parts that the tracker keeps."""
    a = analyze(job.description, job.title)
    job.required_skills, job.preferred_skills = a.required_skills, a.preferred_skills
    if a.min_years is not None:
        job.experience_text = f"{a.min_years:g}" + (f" to {a.max_years:g}" if a.max_years else "+") + " years"
    job.work_authorization = " | ".join(x for x in dict.fromkeys((a.citizenship, a.us_person, a.clearance, a.no_sponsorship, a.never_sponsorship, a.no_student_permit, a.offers_sponsorship)) if x)[:600]
    return a
