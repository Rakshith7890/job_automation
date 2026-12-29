"""Drafts messages from true facts. It only writes text: nothing here can send anything."""
from __future__ import annotations

import re

from .facts import unsupported
from .models import Achievement, Job, JobAnalysis, Profile
from .resume.build import _best, _list, _weights
from .matching import Candidate

KINDS = ("linkedin", "recruiter", "referral", "follow-up", "cover-letter", "interview")
LINKEDIN_LIMIT = 300


def _lower_first(s: str) -> str:
    w = s.split(" ", 1)[0]
    return s if w.isupper() else s[0].lower() + s[1:]


def _i(x: Achievement) -> str:
    return "I " + _lower_first(x.text.rstrip("."))


def draft(kind: str, p: Profile, job: Job, a: JobAnalysis, name: str = "") -> str:
    if kind not in KINDS:
        raise ValueError(f"choose one of: {', '.join(KINDS)}")
    w, c = _weights(a), Candidate(p)
    facts = _best([x for e in p.experience for x in e.achievements], w, 3) or _best([x for e in p.projects for x in e.achievements], w, 3)
    if not facts:
        raise ValueError("Your profile needs at least one achievement first")
    skills = [s for s in a.all_skills if s in c.all][:4]
    hello, me, head = f"Hi {name}," if name else "Hello,", p.contact.full_name, _lower_first(p.headline)
    art = "an" if head[0].lower() in "aeiou" else "a"
    role, co = job.title, job.company
    req = f" (requisition {job.requisition_id})" if job.requisition_id else ""
    use = f"The role asks for {_list(skills)}, which I have used" if skills else "The work is close to what I do now"
    links = " | ".join(x for x in (p.contact.linkedin, p.contact.github) if x)
    sign = "\n".join(x for x in ("Best regards,", me, p.contact.email, p.contact.phone, links) if x)

    if kind == "linkedin":
        options = [f"{hello} I'm {art} {head} interested in the {role} role at {co}. {_i(f)}. I'd like to connect and learn more about the team." for f in facts]
        options.append(f"{hello} I'm {art} {head} interested in the {role} role at {co}. I'd like to connect and learn more about the team.")
        out = next((o for o in options if len(o) <= LINKEDIN_LIMIT), options[-1][:LINKEDIN_LIMIT])
    elif kind == "recruiter":
        out = f"Subject: {role} at {co}{req}\n\n{hello}\n\nI'm {art} {head}, and I'm writing about the {role} role at {co}. {use}.\n\nTwo examples of my work:\n" + \
              "\n".join(f"- {f.text}" for f in facts[:2]) + f"\n\nIf you are the right person for this role, could we find 15 minutes to talk? My resume is attached.\n\n{sign}"
    elif kind == "referral":
        out = f"Subject: Would you refer me for {role} at {co}?\n\n{hello}\n\nI plan to apply for the {role} role at {co}{req}, and I saw that you work there. I'm {art} {head}. {_i(facts[0])}.\n\n" \
              f"If you're comfortable doing so, would you refer me? I can send my resume and a short summary to make it easy. If not, I'd still value any advice about the team.\n\nPosting: {job.url}\n\n{sign}"
    elif kind == "follow-up":
        out = f"Subject: Following up on my {role} application\n\n{hello}\n\nI applied for the {role} role at {co}{req} and wanted to check on its status. I'm still very interested. {_i(facts[0])}, and I would bring the same approach to this role.\n\n" \
              f"Is there anything else I can send that would help?\n\n{sign}"
    elif kind == "cover-letter":
        where = p.experience and sorted(p.experience, key=lambda e: e.start)[-1]
        now = f" I {'work' if not where.end else 'most recently worked'} as {'an' if where.title[0].lower() in 'aeiou' else 'a'} {where.title} at {where.company}." if where else ""
        proj = sorted(p.projects, key=lambda x: -sum(w.get(s, 0) for s in c.projects[x.name]))[:1]
        out = f"Subject: Application for {role}\n\nDear {name or 'hiring team'},\n\nI am applying for the {role} role at {co}{req}.{now} {use}.\n\n" + " ".join(_i(f) + "." for f in facts[:2])
        if proj:
            out += f"\n\nOutside that work, my project {proj[0].name} is relevant too. {_i(proj[0].achievements[0])}."
        out += f"\n\n[Add one or two sentences here about why {co} interests you. Only you can write that part.]\n\nThank you for your time.\n\n{sign}"
    else:
        gaps = [s for s in a.required_skills if s not in c.all]
        qs = [f"Tell me about yourself, and why you want the {role} role at {co}."]
        qs += [f"Walk me through this: “{f.text}”. What was your part, and what would you do differently?" for f in facts]
        qs += [f"How have you used {s}? Describe a problem you hit and how you solved it." for s in skills]
        qs += [f"The job asks for {s}, which is not in your profile. How would you get up to speed?" for s in gaps[:3]]
        qs += [f"How would you approach this part of the job: “{r[:160]}”?" for r in a.responsibilities[:3]]
        qs += ["What questions do you have for us?"]
        return "\n".join(f"{i}. {q}" for i, q in enumerate(qs, 1))
    about_job = " ".join([role, co, job.requisition_id, job.url, name, p.contact.phone, p.contact.email, links, "15"])
    bad = unsupported(re.sub(r"https?://\S+", "", out).replace(p.contact.phone or "\0", ""), p, about_job)
    if bad:
        raise ValueError("The draft was dropped because it said something your profile doesn't: " + ", ".join(bad))
    return out
