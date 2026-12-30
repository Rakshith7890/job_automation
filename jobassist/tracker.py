"""The tracker: one SQLite file holding every job, every status change and every resume version."""
from __future__ import annotations

import csv
import json
import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .models import Job, MatchResult, Safety, ScamResult, Status, utcnow
from .normalize import job_keys, norm_company, norm_title, same_posting

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
  id INTEGER PRIMARY KEY, title TEXT NOT NULL, company TEXT NOT NULL, company_norm TEXT NOT NULL, title_norm TEXT NOT NULL,
  data TEXT NOT NULL, match TEXT, scam TEXT, score REAL, category TEXT, safety TEXT,
  status TEXT NOT NULL, notes TEXT NOT NULL DEFAULT '', follow_up TEXT, first_seen TEXT NOT NULL, last_seen TEXT NOT NULL, notified TEXT);
CREATE INDEX IF NOT EXISTS jobs_name ON jobs(company_norm, title_norm);
CREATE TABLE IF NOT EXISTS job_keys (key TEXT PRIMARY KEY, job_id INTEGER NOT NULL REFERENCES jobs(id));
CREATE TABLE IF NOT EXISTS events (
  id INTEGER PRIMARY KEY, job_id INTEGER NOT NULL REFERENCES jobs(id), at TEXT NOT NULL, from_status TEXT, to_status TEXT NOT NULL, note TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS resumes (
  id INTEGER PRIMARY KEY, job_id INTEGER NOT NULL REFERENCES jobs(id), version INTEGER NOT NULL, at TEXT NOT NULL, tex TEXT NOT NULL, pdf TEXT NOT NULL, report TEXT NOT NULL,
  UNIQUE(job_id, version));
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""
# History is only ever added to.
SCHEMA += "".join(f"CREATE TRIGGER IF NOT EXISTS events_no_{op} BEFORE {op} ON events BEGIN SELECT RAISE(ABORT, 'history cannot be changed'); END;\n" for op in ("UPDATE", "DELETE"))

SUBMITTED = {Status.APPLIED, Status.RECRUITER, Status.INTERVIEW, Status.ASSESSMENT, Status.REJECTED, Status.OFFER}
AUTOMATIC = {Status.DISCOVERED, Status.SHORTLISTED, Status.INELIGIBLE, Status.SUSPICIOUS}


class TrackerError(Exception):
    pass


class Row:
    """One tracked job."""

    def __init__(self, r: sqlite3.Row):
        self.id: int = r["id"]
        self.job = Job.model_validate_json(r["data"])
        self.match = MatchResult.model_validate_json(r["match"]) if r["match"] else None
        self.scam = ScamResult.model_validate_json(r["scam"]) if r["scam"] else None
        self.status = Status(r["status"])
        self.notes: str = r["notes"]
        self.follow_up: str | None = r["follow_up"]
        self.first_seen: str = r["first_seen"]
        self.last_seen: str = r["last_seen"]
        self.notified: str | None = r["notified"]


class Tracker:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        if str(path) != ":memory:":
            self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.db = sqlite3.connect(str(path), timeout=20, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys=ON")
        self.db.executescript(SCHEMA)
        if str(path) != ":memory:":
            try:
                self.path.chmod(0o600)
            except OSError:
                pass

    def close(self) -> None:
        self.db.close()

    @contextmanager
    def _tx(self):
        self.db.execute("BEGIN IMMEDIATE")
        try:
            yield
        except BaseException:
            self.db.execute("ROLLBACK")
            raise
        self.db.execute("COMMIT")

    # ------------------------------------------------------------ jobs
    def _find(self, job: Job) -> int | None:
        for k in job_keys(job):
            if r := self.db.execute("SELECT job_id FROM job_keys WHERE key=?", (k,)).fetchone():
                return r[0]
        for r in self.db.execute("SELECT id, data FROM jobs WHERE company_norm=? AND title_norm=?", (norm_company(job.company), norm_title(job.title))):
            if same_posting(job, Job.model_validate_json(r["data"])):
                return r["id"]
        return None

    def upsert(self, job: Job, match: MatchResult, scam: ScamResult) -> tuple[int, bool]:
        """Adds a job, or refreshes the one already there without touching your status, notes or history."""
        now = utcnow().isoformat()
        with self._tx():
            jid = self._find(job)
            new = jid is None
            if new:
                cur = self.db.execute(
                    "INSERT INTO jobs(title,company,company_norm,title_norm,data,status,first_seen,last_seen) VALUES(?,?,?,?,?,?,?,?)",
                    (job.title, job.company, norm_company(job.company), norm_title(job.title), job.model_dump_json(), Status.DISCOVERED.value, now, now))
                jid = cur.lastrowid
                self._event(jid, None, Status.DISCOVERED, f"Found on {job.source}")
            else:
                old = Job.model_validate_json(self.db.execute("SELECT data FROM jobs WHERE id=?", (jid,)).fetchone()[0])
                if old.source != job.source and len(old.description) >= len(job.description):
                    job = old  # keep the fuller copy when two sources list the same job
                elif old.posted_at and (not job.posted_at or old.posted_at < job.posted_at):
                    job = job.model_copy(update={"posted_at": old.posted_at})  # an edit is not a new posting
                if job is old:
                    self.db.execute("UPDATE jobs SET last_seen=? WHERE id=?", (now, jid))
                else:
                    self.db.execute("UPDATE jobs SET data=?, last_seen=? WHERE id=?", (job.model_dump_json(), now, jid))
            for k in job_keys(job):
                self.db.execute("INSERT OR IGNORE INTO job_keys VALUES(?,?)", (k, jid))
            row = self.db.execute("SELECT match FROM jobs WHERE id=?", (jid,)).fetchone()
            if new or row["match"] is None or not (not new and job is old):
                self._judge(jid, match, scam)
        return jid, new

    def _judge(self, jid: int, match: MatchResult, scam: ScamResult) -> None:
        self.db.execute("UPDATE jobs SET match=?, scam=?, score=?, category=?, safety=? WHERE id=?",
                        (match.model_dump_json(), scam.model_dump_json(), match.score, match.category, scam.safety.value, jid))
        now = Status(self.db.execute("SELECT status FROM jobs WHERE id=?", (jid,)).fetchone()[0])
        want = Status.SUSPICIOUS if scam.safety is Safety.SUSPICIOUS else Status.INELIGIBLE if not match.eligible \
            else Status.SHORTLISTED if match.category in ("Strong match", "Good match") else Status.DISCOVERED
        # Only the app's own early statuses move on their own. Once you act on a job, its status is yours.
        if now in AUTOMATIC and want is not now and not (now is Status.SHORTLISTED and want is Status.DISCOVERED):
            why = "; ".join(scam.reasons) if want is Status.SUSPICIOUS else match.recommendation
            self._set(jid, now, want, why[:500])

    def judge(self, jid: int, match: MatchResult, scam: ScamResult) -> None:
        with self._tx():
            self._judge(jid, match, scam)

    def get(self, jid: int) -> Row:
        r = self.db.execute("SELECT * FROM jobs WHERE id=?", (jid,)).fetchone()
        if not r:
            raise TrackerError(f"There is no job {jid}")
        return Row(r)

    def rows(self, *statuses: Status) -> list[Row]:
        sql, args = "SELECT * FROM jobs", []
        if statuses:
            sql += f" WHERE status IN ({','.join('?' * len(statuses))})"
            args = [s.value for s in statuses]
        return [Row(r) for r in self.db.execute(sql + " ORDER BY score DESC, id", args)]

    # ------------------------------------------------------------ status
    def _event(self, jid, old, new, note="") -> None:
        self.db.execute("INSERT INTO events(job_id,at,from_status,to_status,note) VALUES(?,?,?,?,?)",
                        (jid, utcnow().isoformat(), old.value if old else None, new.value, note))

    def _set(self, jid: int, old: Status, new: Status, note: str) -> None:
        self.db.execute("UPDATE jobs SET status=? WHERE id=?", (new.value, jid))
        self._event(jid, old, new, note)

    def set_status(self, jid: int, new: Status, note: str = "", *, confirmed_by_user: bool = False, follow_up_days: int | None = None) -> None:
        row = self.get(jid)
        if new is Status.APPLIED and not confirmed_by_user:
            raise TrackerError("A job is marked Applied only after you confirm that you submitted it")
        if new is row.status:
            return
        with self._tx():
            self._set(jid, row.status, new, note)
            if new is Status.APPLIED and follow_up_days:
                self.db.execute("UPDATE jobs SET follow_up=? WHERE id=?", ((utcnow() + timedelta(days=follow_up_days)).date().isoformat(), jid))
            if new in (Status.REJECTED, Status.WITHDRAWN, Status.OFFER):
                self.db.execute("UPDATE jobs SET follow_up=NULL WHERE id=?", (jid,))

    def note(self, jid: int, text: str) -> None:
        old = self.get(jid).notes
        self.db.execute("UPDATE jobs SET notes=? WHERE id=?", (f"{old}\n{text}".strip(), jid))

    def set_follow_up(self, jid: int, day: str | None) -> None:
        self.get(jid)
        if day:
            datetime.strptime(day, "%Y-%m-%d")
        self.db.execute("UPDATE jobs SET follow_up=? WHERE id=?", (day, jid))

    def due_follow_ups(self, today: str) -> list[Row]:
        return [Row(r) for r in self.db.execute("SELECT * FROM jobs WHERE follow_up IS NOT NULL AND follow_up<=? ORDER BY follow_up", (today,))]

    def events(self, jid: int | None = None) -> list[dict]:
        q = "SELECT * FROM events" + (" WHERE job_id=?" if jid else "") + " ORDER BY id"
        return [dict(r) for r in self.db.execute(q, (jid,) if jid else ())]

    def ever(self, *statuses: Status) -> set[int]:
        """Jobs that have reached any of these statuses at some point."""
        q = f"SELECT DISTINCT job_id FROM events WHERE to_status IN ({','.join('?' * len(statuses))})"
        return {r[0] for r in self.db.execute(q, [s.value for s in statuses])}

    def why_not_apply(self, jid: int, cooldown_days: int, per_company: dict[str, int] | None = None) -> str | None:
        """The reason an application should not be prepared, or None."""
        row = self.get(jid)
        if row.status in SUBMITTED or jid in self.ever(Status.APPLIED):
            return "You already applied to this job"
        if row.status in (Status.SUSPICIOUS, Status.INELIGIBLE, Status.WITHDRAWN):
            return f"Its status is {row.status.value}"
        if row.scam and row.scam.safety is Safety.SUSPICIOUS:
            return "It has serious warning signs"
        if row.match and not row.match.eligible:
            return row.match.recommendation
        company = norm_company(row.job.company)
        days = {norm_company(k): v for k, v in (per_company or {}).items()}.get(company, cooldown_days)
        q = "SELECT j.title_norm, MAX(e.at) AS at FROM events e JOIN jobs j ON j.id=e.job_id WHERE e.to_status=? AND j.company_norm=? GROUP BY j.id"
        for r in self.db.execute(q, (Status.APPLIED.value, company)):
            ago = (utcnow() - datetime.fromisoformat(r["at"])).days
            if ago < days:
                return f"You applied to {row.job.company} {ago} days ago, and your waiting period is {days} days"
        return None

    # ------------------------------------------------------------ resumes and other records
    def next_version(self, jid: int) -> int:
        return (self.db.execute("SELECT MAX(version) FROM resumes WHERE job_id=?", (jid,)).fetchone()[0] or 0) + 1

    def add_resume(self, jid: int, version: int, tex: str, pdf: str, report: dict) -> None:
        self.db.execute("INSERT INTO resumes(job_id,version,at,tex,pdf,report) VALUES(?,?,?,?,?,?)", (jid, version, utcnow().isoformat(), tex, pdf, json.dumps(report)))
        if self.get(jid).status in (Status.DISCOVERED, Status.SHORTLISTED):
            self.set_status(jid, Status.RESUME_GENERATED, f"Resume version {version}")

    def resumes(self, jid: int) -> list[dict]:
        return [dict(r) | {"report": json.loads(r["report"])} for r in self.db.execute("SELECT * FROM resumes WHERE job_id=? ORDER BY version", (jid,))]

    def mark_notified(self, ids: list[int]) -> None:
        self.db.executemany("UPDATE jobs SET notified=? WHERE id=?", [(utcnow().isoformat(), i) for i in ids])

    def meta(self, key: str) -> str | None:
        r = self.db.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return r[0] if r else None

    def set_meta(self, key: str, value: str) -> None:
        self.db.execute("INSERT INTO meta VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))

    def export_csv(self, path: str | Path) -> int:
        rows = self.rows()
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f)
            w.writerow("id title company location posted salary_min salary_max workplace employment_type score category safety status experience required_skills preferred_skills work_authorization follow_up first_seen source url resume notes".split())
            for r in rows:
                j, res = r.job, self.resumes(r.id)
                w.writerow([csv_safe(x) for x in (
                    r.id, j.title, j.company, j.location, j.posted_at.date().isoformat() if j.posted_at else "", j.salary_min, j.salary_max, j.workplace, j.employment_type,
                    r.match.score if r.match else "", r.match.category if r.match else "", r.scam.safety.value if r.scam else "", r.status.value, j.experience_text,
                    "; ".join(j.required_skills), "; ".join(j.preferred_skills), j.work_authorization, r.follow_up, r.first_seen[:10], j.source, j.url, res[-1]["pdf"] if res else "", r.notes)])
        return len(rows)


def csv_safe(v) -> str:
    """Stops a spreadsheet from running text in a job posting as a formula."""
    if v is None:
        return ""
    s = str(v)
    return "'" + s if isinstance(v, str) and re.match(r"[=+\-@\t\r]", s) else s
