"""Decides what to do with each form field. Plain rules, no guessing.

Every field gets one of three answers: fill it with this value, it is sensitive so leave it to the
person, or it is unclear so leave it to the person.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from ..models import Profile

# Checked first. These are never filled, even when the profile or approved answers could.
SENSITIVE = re.compile(r"""
  \bgender\b|\bsex\b|sexual|orientation|transgender|pronoun|\brace\b|\bracial|ethnic|hispanic|latin[oax]|veteran|military|disab|accommodat
  |religio|marital|pregnan|\bage\b|\bage\s|over\s18|18\syears|date\sof\sbirth|birth|\bdob\b|national\s(?:id|origin)|nationality|citizen|passport|social\ssecurity|\bssn\b
  |sponsor|visa\b|immigra|work\s(?:permit|auth)|authori[sz]ed|authori[sz]ation|legally|right\sto\swork|eligible\sto\swork|\bh-?1b|\bopt\b|\bcpt\b|clearance|export\scontrol|u\.?s\.?\sperson
  |criminal|convict|felony|arrest|background\scheck|drug|lawsuit|non-?compete|restrictive\scovenant|government\sofficial
  |bank|routing|credit\scard|salary\shistory|current\s(?:salary|compensation)
  |consent|\bagree|certif(?:y|ication\sthat)|acknowledg|terms|privacy|signature|\bsign\b|attest|password|passcode|verification\scode|one[-\s]time|captcha""", re.I | re.X)

# (what the label or name must match, what it must not match, how to get the value)
RULES: list[tuple[str, str, str]] = [
    (r"^(?:legal |preferred )?first[ _-]?name|^given[ _-]?name|^fname$|first_name", r"last|full|preferred|company|reference|emergency", "first_name"),
    (r"^(?:legal )?last[ _-]?name|^surname|^family[ _-]?name|^lname$|last_name", r"first|full|company|reference|emergency", "last_name"),
    (r"^(?:your |legal )?full (?:legal )?name|^(?:your )?name$|^legal name$", r"company|user|reference|school|emergency|file|preferred", "full_name"),
    (r"^(?:your )?e-?mail(?: address)?$|^email|confirm (?:your )?e-?mail", r"reference|referr|manager|alternate|emergency|recruiter|supervisor", "email"),
    (r"^(?:your |mobile |cell |primary )?(?:phone|telephone|mobile|cell)(?: ?number| ?no\.?)?$|^phone(?!.*(?:type|ext|code|country))", r"reference|emergency|type|extension|country|code|manager", "phone"),
    (r"linked-?in", r"how|hear", "linkedin"),
    (r"git-?hub", r"how", "github"),
    (r"^(?:personal )?(?:website|portfolio)(?: url| link)?$|^other website$|^website", r"company|employer", "website"),
    (r"^(?:current )?city$|^(?:current )?location(?: \(city\))?$|^city[, /]+state$|^where are you (?:currently )?(?:located|based)", r"prefer|desired|office|relocat|company|school", "location"),
    (r"^state(?:/province)?$|^(?:state|province|region)$", r"statement|united", "state"),
    (r"^country(?: of residence)?$", r"code|birth|phone", "country"),
    (r"^(?:current |most recent )?(?:company|employer)(?: name)?$|^org$", r"why|how|previous", "current_company"),
    (r"^(?:current |most recent )(?:job )?(?:title|role|position)$", r"desired", "current_title"),
]
AUTOCOMPLETE = {"given-name": "first_name", "family-name": "last_name", "name": "full_name", "email": "email", "tel": "phone", "address-level2": "city", "address-level1": "state", "country-name": "country"}
RESUME = re.compile(r"\bresume\b|\br[ée]sum[ée]\b|\bcv\b|curriculum", re.I)


@dataclass
class Decision:
    action: str            # fill, upload, sensitive, unclear
    value: str = ""
    source: str = ""


def values(p: Profile) -> dict[str, str]:
    c = p.contact
    now = next((e for e in sorted(p.experience, key=lambda e: e.start, reverse=True) if not e.end), None)
    return {"first_name": c.first_name, "last_name": c.last_name, "full_name": c.full_name, "email": c.email, "phone": c.phone, "linkedin": c.linkedin, "github": c.github,
            "website": c.website, "city": c.city, "location": ", ".join(x for x in (c.city, c.state) if x), "state": c.state, "country": c.country,
            "current_company": now.company if now else "", "current_title": now.title if now else ""}


def _clean(s: str) -> str:
    s = re.sub(r"\(?\b(?:required|optional)\b\)?|[*✱:?]", " ", s or "", flags=re.I)
    return " ".join(s.split())


def decide(f: dict, p: Profile) -> Decision:
    """`f` has: label, name, id, type, autocomplete, placeholder, group."""
    label = _clean(f.get("label", ""))
    group = _clean(f.get("group", ""))
    tech = " ".join(re.sub(r"[_\-\[\].]+|(?<=[a-z])(?=[A-Z])", " ", f.get(k) or "") for k in ("name", "id"))
    everything = " ".join([group, label, tech, f.get("placeholder") or "", " ".join(f.get("options") or [])[:400] if f.get("type") in ("radio", "checkbox") else ""])
    if f.get("type") == "password" or SENSITIVE.search(everything):
        return Decision("sensitive")
    if f.get("type") == "file":
        about = f"{group} {label} {tech}"
        return Decision("upload") if RESUME.search(about) and not re.search(r"cover|transcript|portfolio|other", about, re.I) else Decision("unclear")
    for a in p.approved_answers:
        if a.question.lower() in f"{group} {label}".lower():
            return Decision("fill", a.answer, "your approved answer")
    if f.get("type") in ("radio", "checkbox"):
        return Decision("unclear")
    vals = values(p)
    key = AUTOCOMPLETE.get((f.get("autocomplete") or "").split(" ")[-1])
    if key and label and re.search(r"reference|emergency|manager|referr", label, re.I):
        key = None
    if not key:
        # The visible label decides. The technical name is used only when there is no label.
        text = label or _clean(f.get("placeholder", "")) or _clean(tech)
        tails = [text] if label else [text, *(" ".join(text.split()[-n:]) for n in (2, 1))]  # "job application first name"
        for want, never, k in RULES:
            if len(text) <= 60 and any(re.search(want, t, re.I) for t in tails) and not re.search(never, text, re.I):
                key = k
                break
    if key and vals.get(key):
        return Decision("fill", vals[key], key)
    return Decision("unclear")


def pick_option(options: list[str], value: str) -> str | None:
    """The one option that means `value`. None when it is absent or there are several."""
    from ..normalize import STATES
    want = {value.strip().lower()}
    if value.upper() in STATES:
        want.add(STATES[value.upper()])
    if value.lower() in ("united states", "usa", "us"):
        want |= {"united states", "usa", "us", "united states of america", "united states (us)", "u.s."}
    hits = [o for o in options if o.strip().lower() in want]
    return hits[0] if len(set(hits)) == 1 else None
