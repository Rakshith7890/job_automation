"""Writes the dashboard: one HTML file built from the tracker's own records."""
from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path

import pandas as pd

from .analysis import analyze
from .models import Status, utcnow
from .tracker import Row, Tracker

TEMPLATE = Path(__file__).parent / "templates" / "dashboard.html"


def stats(tr: Tracker, fresh_hours: int = 24) -> dict:
    """Counts come from the history, so an application that later became an interview still counts as applied."""
    rows = tr.rows()
    applied = tr.ever(Status.APPLIED)
    interviews = tr.ever(Status.INTERVIEW)
    cutoff = utcnow() - timedelta(hours=fresh_hours)
    return {
        "discovered": len(rows),
        "strong": sum(1 for r in rows if r.match and r.match.category == "Strong match" and r.status is not Status.SUSPICIOUS),
        "fresh": sum(1 for r in rows if r.job.posted_at and r.job.posted_at >= cutoff),
        "prepared": len(tr.ever(Status.PREPARED)), "applied": len(applied), "interviews": len(interviews), "offers": len(tr.ever(Status.OFFER)),
        "conversion": len(applied & interviews) / len(applied) if applied else None,
    }


def by_company(tr: Tracker) -> list[list]:
    rows = tr.rows()
    if not rows:
        return []
    sets = [tr.ever(s) for s in (Status.APPLIED, Status.INTERVIEW, Status.OFFER, Status.REJECTED)]
    df = pd.DataFrame([[r.job.company, 1, *(int(r.id in s) for s in sets)] for r in rows], columns=["company", "found", "applied", "interviews", "offers", "rejected"])
    g = df.groupby("company", as_index=False).sum().sort_values(["applied", "found", "company"], ascending=[False, False, True])
    return [[str(r[0]), *map(int, r[1:])] for r in g.head(50).itertuples(index=False)]


def _salary(j) -> str:
    if not j.salary_max and not j.salary_min:
        return ""
    lo, hi = j.salary_min, j.salary_max
    f = (lambda v: f"{v:,.0f}")
    return f"{j.salary_currency} {f(lo) if lo else ''}{' to ' if lo and hi else ''}{f(hi) if hi else ''}{' an hour' if j.salary_interval == 'hour' else ''}".strip()


def _job(r: Row, tr: Tracker, public: bool) -> dict:
    j, m = r.job, r.match
    out = {"title": j.title, "company": j.company, "location": j.location, "posted": j.posted_at.isoformat() if j.posted_at else None, "salary": _salary(j), "workplace": j.workplace,
           "safety": r.scam.safety.value if r.scam else "Not checked", "warnings": r.scam.reasons if r.scam else [], "source": j.source, "url": j.url,
           "years": analyze(j.description, j.title).min_years, "skills": j.required_skills + j.preferred_skills, "auth": j.work_authorization}
    if public:
        return out  # nothing about you: no scores, status, notes or resumes
    res = tr.resumes(r.id)
    pdf = Path(res[-1]["pdf"]).resolve() if res else None
    return out | {"id": r.id, "score": m.score if m else None, "category": m.category if m else "", "reasons": m.reasons if m else [], "check": m.check_yourself if m else [],
                  "missing": [f"{x.text} ({'required' if x.verified else 'preferred or inferred'})" for x in m.missing] if m else [],
                  "blockers": [f"{b.text}: “{b.evidence}”" for b in m.blockers] if m else [], "status": r.status.value, "follow_up": r.follow_up, "notes": r.notes,
                  "resume": pdf.as_uri() if pdf and pdf.exists() else None}


def write_dashboard(tr: Tracker, path: str | Path, fresh_hours: int = 24, public: bool = False) -> Path:
    s = stats(tr, fresh_hours)
    tiles = [["Jobs found", s["discovered"]], [f"Posted in the last {fresh_hours} hours", s["fresh"]]]
    if not public:
        tiles += [["Strong matches", s["strong"]], ["Applications prepared", s["prepared"]], ["Applications submitted", s["applied"]], ["Interviews", s["interviews"]], ["Offers", s["offers"]],
                  ["Applications that led to an interview", "-" if s["conversion"] is None else f"{s['conversion']:.0%}"]]
    data = {"made": utcnow().isoformat(), "public": public, "tiles": tiles, "jobs": [_job(r, tr, public) for r in tr.rows()], "companies": [] if public else by_company(tr)}
    # Job text comes from strangers, so it must not be able to close the script tag
    blob = json.dumps(data, ensure_ascii=False).replace("<", "\\u003c").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(TEMPLATE.read_text("utf-8").replace("__DATA__", blob), encoding="utf-8")
    return path


