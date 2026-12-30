"""Looks for signs of a fake or harmful posting, and says what it saw."""
from __future__ import annotations

import re
from urllib.parse import urlsplit

from .models import Job, Safety, ScamResult
from .normalize import norm_company

ATS_HOSTS = ("greenhouse.io", "lever.co", "ashbyhq.com", "myworkdayjobs.com", "smartrecruiters.com", "amazon.jobs",
             "icims.com", "workable.com", "bamboohr.com", "jobvite.com")
BOARD_HOSTS = ("remoteok.com", "remotive.com", "arbeitnow.com")
SHORTENERS = ("bit.ly", "tinyurl.com", "t.co", "goo.gl", "cutt.ly", "rb.gy", "is.gd", "ow.ly", "shorturl.at", "rebrand.ly", "tiny.cc")
FREE_MAIL = r"(?:gmail|yahoo|hotmail|outlook|aol|proton(?:mail)?|icloud|mail|gmx)\.[a-z.]{2,6}"

# (points, what to tell the person, pattern). 5 points or more is suspicious; 2 to 4 is a caution.
RULES = [
    (5, "asks you to pay a fee", r"\b(?:application|registration|processing|training|onboarding|recruitment|background check)\s+fee\b|\bpay\b[^.\n]{0,40}\bto (?:apply|start|secure|be considered)"),
    (5, "asks you to buy equipment", r"\b(?:purchase|buy)\b[^.\n]{0,40}\b(?:equipment|laptop|gift cards?|software)\b[^.\n]{0,60}\b(?:vendor|reimburse\w*|before|upfront|yourself)|\breimburse\w*[^.\n]{0,50}\b(?:purchase|buy)\w*[^.\n]{0,20}\b(?:laptop|office equipment)"),
    (5, "mentions payment by gift card or cryptocurrency", r"\b(?:pay(?:ment|able)?|paid|salary|deposit|send|wages?)\b[^.\n]{0,40}\b(?:gift cards?|bitcoin|btc|usdt|crypto(?:currency)?)\b"),
    (5, "describes a check-deposit scheme", r"\b(?:deposit|cash)\b[^.\n]{0,25}\b(?:check|cheque)\b|\b(?:mail|send) you a (?:check|cheque)\b"),
    (5, "asks for bank or identity details up front", r"\b(?:send|provide|submit|give|share|need|require)\b[^.\n]{0,50}\b(?:bank (?:account|details|login)|routing number|social security|ssn|credit card|passport (?:copy|number)|driver.?s licen[cs]e (?:photo|copy))\b"),
    (4, "interviews only over a messaging app", r"\b(?:interview|contact|text|message|reach|add)\b[^.\n]{0,50}\b(?:telegram|whatsapp|signal app|wechat|google hangouts?)\b"),
    (3, "gives a personal email address for the recruiter", rf"\b[\w.+-]+@{FREE_MAIL}\b"),
    (2, "promises unusually easy money", r"\b(?:no experience (?:needed|required)[^.\n]{0,60}\$\s?\d{2,}|earn \$?\d[\d,]*\s*(?:per|a|/)\s*(?:day|week)|guaranteed income|get rich)\b"),
]
DENIES = re.compile(r"\b(?:never|not(?! worry| hesitate)|won.t|doesn.t|don.t(?! worry| hesitate)|beware|fraud\w*|scam\w*|phishing)\b", re.I)


def host_in(host: str, names) -> bool:
    return any(host == n or host.endswith("." + n) for n in names)


def host_of(url: str) -> str:
    return (urlsplit(url).hostname or "").lower().rstrip(".")


def known_application_host(url: str, company: str) -> bool:
    """A known application system, or an address that carries the company's own name."""
    host = host_of(url)
    if host_in(host, ATS_HOSTS):
        return True
    name = norm_company(company).replace(" ", "")
    labels = host.split(".")
    return len(name) >= 3 and len(labels) >= 2 and labels[-2].replace("-", "") == name


def check(job: Job, extra_text: str = "") -> ScamResult:
    text = f"{job.title}\n{job.description}\n{extra_text}"
    points, reasons = 0, []
    for pts, label, pat in RULES:
        for m in re.finditer(pat, text, re.I):
            start = max(text.rfind(c, 0, m.start()) for c in ".\n!?") + 1
            lead = text[max(start, m.start() - 80): m.end()]
            # "We never ask for payment" is a warning about scams, not a scam.
            if DENIES.search(lead):
                continue
            points += pts
            reasons.append(f"It {label}: “{' '.join(m[0].split())[:120]}”")
            break
    host = host_of(job.url)
    if host_in(host, SHORTENERS):
        points += 5
        reasons.append(f"The link hides its destination behind a shortener ({host})")
    elif re.fullmatch(r"[\d.]+", host) or "xn--" in host:
        points += 5
        reasons.append(f"The application address is unusual ({host})")
    elif not host_in(host, BOARD_HOSTS) and not known_application_host(job.url, job.company):
        points += 2
        reasons.append(f"The application address ({host}) is not a known hiring site and does not match the company name")
    if job.url.lower().startswith("http://"):
        points += 2
        reasons.append("The application page is not encrypted (http)")
    safety = Safety.SUSPICIOUS if points >= 5 else Safety.CAUTION if points >= 2 else Safety.OK
    return ScamResult(safety=safety, points=points, reasons=reasons)
