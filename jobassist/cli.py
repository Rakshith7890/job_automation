"""The command line. Run `python -m jobassist --help`."""
from __future__ import annotations

import argparse
import json
import logging
import re
import shutil
import sys
import webbrowser
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

from . import __version__
from .analysis import analyze
from .config import ConfigError, Settings, load_profile, load_settings, load_sources, setup_logging
from .dashboard import stats, write_dashboard
from .discovery import discover, record
from .http import Http, SourceError
from .matching import match
from .models import Job, Profile, Safety, Status, utcnow
from .resume import ResumeError, make_resume
from .resume.build import file_stem
from .scam import check
from .tracker import Row, Tracker, TrackerError

log = logging.getLogger(__name__)
READY = (Status.DISCOVERED, Status.SHORTLISTED, Status.RESUME_GENERATED, Status.PREPARED)


class App:
    def __init__(self, args):
        self.args = args
        self.st: Settings = load_settings(args.settings)
        self._profile: Profile | None = None
        self._tr: Tracker | None = None

    @property
    def profile(self) -> Profile:
        if not self._profile:
            self._profile = load_profile(self.st.private_dir / "profile.yaml")
        return self._profile

    @property
    def tr(self) -> Tracker:
        if not self._tr:
            self._tr = Tracker(self.st.db)
        return self._tr

    @property
    def today(self) -> str:
        return datetime.now(ZoneInfo(self.st.schedule.timezone)).date().isoformat()

    def dashboard(self) -> Path:
        self.tr.export_csv(self.st.private_dir / "tracker.csv")
        return write_dashboard(self.tr, self.st.private_dir / "dashboard.html", self.st.search.fresh_hours)

    def resume_for(self, r: Row, job: Job | None = None) -> Path:
        job = job or r.job
        own = self.st.private_dir / "summaries" / f"{r.id}.txt"  # your own opening paragraph for this job, if you wrote one
        res = make_resume(self.profile, job, analyze(job.description, job.title), self.st, own_summary=own.read_text("utf-8") if own.exists() else "")
        v = self.tr.next_version(r.id)
        folder = self.st.private_dir / "resumes"
        folder.mkdir(parents=True, exist_ok=True)
        base = folder / file_stem(self.profile, job, r.id, v)
        tex, pdf = Path(f"{base}.tex"), Path(f"{base}.pdf")
        tex.write_text(res.tex, "utf-8")
        pdf.write_bytes(res.pdf)
        self.tr.add_resume(r.id, v, str(tex), str(pdf), res.report())
        cov = f"covers {len(res.shown)} of the {len(res.asked)} skills it names" if res.asked else "general version"
        print(f"  Resume: {pdf} ({res.pages} page{"s" if res.pages > 1 else ""}, {cov})")
        for w in res.warnings:
            print(f"    Note: {w}")
        return pdf


def line(r: Row) -> str:
    flag = "" if not r.scam or r.scam.safety is Safety.OK else f" [{r.scam.safety.value}]"
    return f"#{r.id:<4} {r.match.score if r.match else 0:>5.1f}  {r.match.category if r.match else '':<15} {r.job.title[:44]:<44}  {r.job.company[:22]:<22}  {r.job.location[:26]:<26}  {r.status.value}{flag}"


def cmd_init(app: App) -> int:
    dst = app.st.private_dir / "profile.yaml"
    if dst.exists():
        print(f"{dst} already exists, so it was left alone.")
        return 0
    dst.parent.mkdir(parents=True, exist_ok=True, mode=0o700)  # only your user account can open it
    shutil.copy(Path(app.args.settings).parent / "profile.example.yaml", dst)
    print(f"Made {dst} with a made-up person in it. Replace everything with your own details, then run: python -m jobassist check")
    return 0


def _is_example(p: Profile) -> bool:
    return p.contact.email.endswith("@example.com")


def cmd_check(app: App) -> int:
    from .resume.pdf import INSTALL, engine
    p = app.profile
    print(f"Profile: valid. {p.years():g} years of professional experience, {len(p.projects)} projects.")
    if _is_example(p):
        print("  It still holds the made-up person. Replace the details before you apply anywhere.")
    w = p.work_authorization
    for k in ("authorized_in_us", "requires_sponsorship", "us_citizen", "security_clearance"):
        if getattr(w, k) is None:
            print(f"  work_authorization.{k} is not stated, so jobs that depend on it are marked for you to check.")
    print(f"Sources: {sum(s.enabled for s in load_sources(app.args.sources))} turned on.")
    print("LaTeX: found." if engine() else INSTALL)
    print(f"AI rewording: {'on' if app.st.llm.enabled and app.st.llm.allow_candidate_data else 'off'}.")
    return 0


def cmd_discover(app: App) -> int:
    rep = discover(app.st, load_sources(app.args.sources), app.profile, app.tr)
    print(rep.summary())
    for r in sorted((app.tr.get(i) for i in rep.new), key=lambda r: -(r.match.score if r.match else 0))[:15]:
        print(line(r))
    from .notify import notify
    notify(app.tr, app.st.notifications, app.today)
    print(f"Dashboard: {app.dashboard()}")
    enabled = [s for s in load_sources(app.args.sources) if s.enabled]
    return 1 if enabled and len(rep.failed) == len(enabled) else 0


def cmd_rescore(app: App) -> int:
    """After you change your profile or weights, judges the jobs you haven't acted on again."""
    rows = app.tr.rows(Status.DISCOVERED, Status.SHORTLISTED, Status.INELIGIBLE, Status.SUSPICIOUS)
    for r in rows:
        app.tr.judge(r.id, match(r.job, analyze(r.job.description, r.job.title), app.profile, app.st.matching), check(r.job))
    app.dashboard()
    print(f"Scored {len(rows)} jobs again.")
    return 0


def cmd_check_sources(app: App) -> int:
    from .sources import fetch
    http, bad = Http(retries=2), 0
    for s in load_sources(app.args.sources):
        if not s.enabled:
            continue
        try:
            n = len(fetch(http, s.model_copy(update={"max_results": 3, "search": s.search[:1]})))
            print(f"  works    {s.label}" + ("" if n else " (no open jobs right now)"))
        except SourceError as e:
            bad += 1
            print(f"  problem  {s.label}: {e}")
    return 1 if bad else 0


def _same_role(j) -> tuple[str, str]:
    """Large employers post one role many times, once per site or opening."""
    title = j.title
    for place in re.split(r"[;/]", j.location):
        title = title.replace(place.strip(), "") if place.strip() else title
    return j.company.casefold(), re.sub(r"\s+[-–|]\s+[^-–|]+,\s*[A-Z]{2}$", "", title).strip(" -–|,").casefold()


def cmd_list(app: App) -> int:
    a = app.args
    rows = [r for r in app.tr.rows(*([Status(a.status)] if a.status else [])) if a.all or a.status or r.status not in (Status.INELIGIBLE, Status.SUSPICIOUS)]
    rows = [r for r in rows if not r.match or r.match.score >= a.min_score]
    groups: dict = {}
    for r in rows:
        groups.setdefault(r.id if a.each else _same_role(r.job), []).append(r)
    for g in list(groups.values())[: a.limit]:
        more = "" if len(g) == 1 else f"  and {len(g) - 1} more like it: {', '.join(f'#{r.id}' for r in g[1:6])}{', ...' if len(g) > 6 else ''}"
        print(line(g[0]) + more)
    print(f"{min(len(groups), a.limit)} of {len(groups)} roles shown, from {len(rows)} postings." + ("" if a.each or len(groups) == len(rows) else " Use --each to list every posting."))
    return 0


def cmd_show(app: App) -> int:
    r = app.tr.get(app.args.id)
    j, m = r.job, r.match
    print(line(r), f"\n{j.url}\nRecommendation: {m.recommendation if m else 'none'}")
    for k in m.parts if m else ():
        print(f"  {k:<12} {m.parts[k]:>4.0%} of {m.weights[k]:g} points")
    for head, xs in (("Why", m.reasons), ("Missing", [f"{x.text} ({'stated requirement' if x.verified else 'preferred or inferred'})" for x in m.missing]),
                     ("Rules it out", [f"{b.text}: “{b.evidence}”" for b in m.blockers]), ("Check yourself", m.check_yourself), ("Warning signs", r.scam.reasons if r.scam else [])) if m else ():
        if xs:
            print(head + ":", *(f"\n  - {x}" for x in xs))
    print("History:", *(f"\n  {e['at'][:16].replace('T', ' ')} UTC  {e['to_status']}  {e['note']}" for e in app.tr.events(r.id)))
    return 0


def _pick(app: App, ids: list[int], limit: int) -> list[Row]:
    if ids:
        return [app.tr.get(i) for i in dict.fromkeys(ids)][:limit]
    ap = app.st.applications
    out, companies = [], set()
    for r in app.tr.rows(Status.SHORTLISTED, Status.RESUME_GENERATED):
        if r.job.company not in companies and app.tr.why_not_apply(r.id, ap.company_cooldown_days, ap.company_cooldowns) is None and r.scam and r.scam.safety is Safety.OK:
            out.append(r)
            companies.add(r.job.company)
    return out[:limit]


def cmd_resume(app: App) -> int:
    bad = 0
    for r in _pick(app, app.args.ids, 50 if app.args.ids else app.st.applications.batch_size):
        print(f"#{r.id} {r.job.title} at {r.job.company}")
        if r.match and not r.match.eligible:
            print(f"  Skipped. {r.match.recommendation}")
            continue
        try:
            app.resume_for(r)
        except ResumeError as e:
            bad = 1
            print(f"  {e}")
    app.dashboard()
    return bad


def review_live(app: App, r: Row, live: str) -> tuple[Job, str | None]:
    """Judges the job again from the words on its page today. Returns the job, and a reason to stop if there is one."""
    # The page can add conditions, so eligibility and safety use both texts
    both = analyze(f"{r.job.description}\n{live}", r.job.title)
    job = r.job if len(r.job.description) > 300 or len(live) < 300 else r.job.model_copy(update={"description": live})
    m, s = match(job, both, app.profile, app.st.matching), check(job, live)
    if not m.eligible or s.safety is Safety.SUSPICIOUS:
        app.tr.judge(r.id, m, s)
        return job, m.recommendation if not m.eligible else "Warning signs: " + "; ".join(s.reasons)
    return job, None


def _tell(rep) -> None:
    if rep.stop:
        print(f"  {rep.stop}")
    for head, xs in (("Filled", rep.filled), ("Yours to answer (red)", rep.yours), ("Not sure, please check (amber)", rep.unclear), ("Couldn't fill", rep.failed)):
        if xs:
            print(f"  {head}: " + "; ".join(xs))


def cmd_apply(app: App) -> int:
    from .browser import Assistant, BrowserError
    if _is_example(app.profile):
        raise ConfigError("Your profile still holds the made-up person. Fill in private/profile.yaml first.")
    ap, open_jobs = app.st.applications, {}
    rows = _pick(app, app.args.ids, min(5, app.args.batch or ap.batch_size))
    if not rows:
        print("Nothing is ready. Run `discover`, or name job numbers, such as: apply 12 15")
        return 0
    with Assistant(app.st.private_dir / "browser-profile") as b:
        for r in rows:
            print(f"\n#{r.id} {r.job.title} at {r.job.company}")
            if why := app.tr.why_not_apply(r.id, ap.company_cooldown_days, ap.company_cooldowns):
                print(f"  Skipped. {why}.")
                continue
            if r.scam and r.scam.safety is Safety.CAUTION and r.id not in app.args.ids:
                continue
            page = None
            try:
                page = b.open(r.job.url)
                seen = b.verify(page, r.job)
                job, stop = review_live(app, r, seen.text)
                if stop:
                    print(f"  Stopped after reading the live page. {stop}")
                    page.close()
                    continue
                pdf = app.resume_for(r, job)
            except (BrowserError, ResumeError) as e:
                print(f"  {e}")
                if page:
                    page.close()
                continue
            tab = {"page": page, "row": r, "pdf": pdf}
            page.on("popup", lambda new, t=tab: t.update(page=new))
            open_jobs[r.id] = tab
            if seen.ok:
                _fill(app, b, tab)
            else:
                print("  Not filled yet:", *(f"\n    - {p}" for p in seen.problems))
        if open_jobs:
            _hand_over(app, b, open_jobs)
    app.dashboard()
    return 0


def _fill(app: App, b, tab: dict) -> None:
    r = tab["row"]
    rep = b.fill(tab["page"], r.job, app.profile, tab["pdf"])
    _tell(rep)
    if rep.filled and app.tr.get(r.id).status in READY and app.tr.get(r.id).status is not Status.PREPARED:
        app.tr.set_status(r.id, Status.PREPARED, f"Filled {len(rep.filled)} fields")


HELP = """
The tabs are open. Check every answer, complete the red and amber fields, then submit in the browser yourself.
  fill 12        fill again, after you open the form or move to its next step
  submitted 12   you submitted it, and it should be marked Applied
  done           close the browser"""


def _hand_over(app: App, b, tabs: dict) -> None:
    print(HELP)
    while True:
        try:
            words = input("> ").split()
        except (EOFError, KeyboardInterrupt):
            return
        if not words:
            continue
        cmd, num = words[0].lower(), int(words[1].lstrip("#")) if len(words) > 1 and words[1].lstrip("#").isdigit() else None
        if cmd in ("done", "quit", "exit"):
            return
        if num is None and len(tabs) == 1:
            num = next(iter(tabs))
        if cmd not in ("fill", "submitted") or num not in tabs:
            print(HELP)
            continue
        try:
            if cmd == "submitted":
                confirm(app, num, input)
                continue
            tab = tabs[num]
            if not tab["page"].is_closed():
                tab["page"].wait_for_timeout(100)  # lets a newly opened tab register
            if tab["page"].is_closed():
                print("  That tab is closed.")
                continue
            seen = b.verify(tab["page"], tab["row"].job)
            # Later steps of a form often leave out the title, so only the address and a closed job stop it here
            stop = [p for p in seen.problems if "address" in p or "closed" in p or "job board" in p]
            if stop:
                print("  " + "; ".join(stop))
                continue
            _, why = review_live(app, tab["row"], seen.text)
            if why:
                print(f"  Stopped. {why}")
                continue
            _fill(app, b, tab)
        except b.Error as e:
            print(f"  The browser reported a problem: {str(e).splitlines()[0][:160]}")


def confirm(app: App, jid: int, ask) -> bool:
    r = app.tr.get(jid)
    if r.status is Status.APPLIED:
        print("  It is already marked Applied.")
        return False
    if ask(f"Did you submit {r.job.title} at {r.job.company} and see a confirmation? Type yes: ").strip().lower() not in ("yes", "y"):
        print("  Not marked.")
        return False
    app.tr.set_status(jid, Status.APPLIED, "Confirmed by you", confirmed_by_user=True, follow_up_days=app.st.applications.follow_up_days)
    print(f"  Marked Applied. Follow up on {app.tr.get(jid).follow_up}.")
    return True


def cmd_status(app: App) -> int:
    new = Status(app.args.status)
    if new is Status.APPLIED:
        confirm(app, app.args.id, input)
    else:
        app.tr.set_status(app.args.id, new, app.args.note or "")
        print(line(app.tr.get(app.args.id)))
    if app.args.note:
        app.tr.note(app.args.id, app.args.note)
    if app.args.follow_up:
        app.tr.set_follow_up(app.args.id, app.args.follow_up)
    app.dashboard()
    return 0


def cmd_outreach(app: App) -> int:
    from .outreach import draft
    r = app.tr.get(app.args.id)
    text = draft(app.args.kind, app.profile, r.job, analyze(r.job.description, r.job.title), app.args.name or "")
    folder = app.st.private_dir / "outreach"
    folder.mkdir(parents=True, exist_ok=True)
    f = folder / f"{r.id}_{app.args.kind}.txt"
    f.write_text(text + "\n", "utf-8")
    print(f"{text}\n\nSaved to {f}. Nothing was sent.")
    return 0


def cmd_dashboard(app: App) -> int:
    if app.args.public:
        path = write_dashboard(app.tr, app.st.private_dir / "public_dashboard.html", app.st.search.fresh_hours, public=True)
        print(f"{path} lists jobs only. It has no scores, statuses, notes or resumes.")
    else:
        path = app.dashboard()
        print(path)
    if app.args.open:
        webbrowser.open(path.resolve().as_uri())
    return 0


def cmd_export(app: App) -> int:
    print(f"Wrote {app.tr.export_csv(app.args.file)} jobs to {app.args.file}")
    return 0


def cmd_followups(app: App) -> int:
    due = app.tr.due_follow_ups(app.today)
    for r in due:
        print(f"{r.follow_up}  {line(r)}")
    print(f"{len(due)} due.")
    return 0


def cmd_schedule(app: App) -> int:
    from .scheduler import next_run, run_forever
    s = app.st.schedule
    print(f"Looking for jobs at {', '.join(s.times)} ({s.timezone}). Next: {next_run(s, utcnow()).astimezone(ZoneInfo(s.timezone)):%a %H:%M}. Leave this window open. Ctrl+C stops it.")
    try:
        run_forever(s, app.tr, lambda: cmd_discover(app))
    except KeyboardInterrupt:
        print("\nStopped.")
    return 0


def cmd_scan(app: App) -> int:
    from .security import scan
    found = scan(".", staged=app.args.staged, profile=app.st.private_dir / "profile.yaml")
    for x in found:
        print(f"  {x}")
    print("No secrets or private data found." if not found else f"{len(found)} problem(s). Fix them before you commit or publish.")
    return 1 if found else 0


def cmd_demo(app: App) -> int:
    """The whole flow on made-up data, offline, in its own folder."""
    out = Path(app.args.out)
    if out.exists() and any(out.iterdir()) and not (out / ".jobassist-demo").exists():
        raise ConfigError(f"{out} already has other files in it. Choose another folder with --out")
    out.mkdir(parents=True, exist_ok=True)
    (out / ".jobassist-demo").touch()
    (out / "jobs.db").unlink(missing_ok=True)
    app.st.private_dir, app._tr = out, None
    app._profile = load_profile(Path(app.args.settings).parent / "profile.example.yaml")
    for raw in json.loads(Path(app.args.settings).parent.parent.joinpath("demo/jobs.json").read_text("utf-8")):
        raw["posted_at"] = utcnow() - timedelta(hours=raw.pop("hours_ago"))
        record(Job.model_validate({"source": "demo", "source_id": raw.get("requisition_id", ""), **raw}), app.profile, app.st, app.tr)
    for r in app.tr.rows():
        print(line(r))
    top = _pick(app, [], 1)[0]
    print(f"\nTailoring a resume for #{top.id}")
    try:
        app.resume_for(top)
    except ResumeError as e:
        print(f"  {e}")
    s = stats(app.tr)
    print(f"\n{s['discovered']} jobs, {s['strong']} strong. Everything here is made up.\nDashboard: {app.dashboard().resolve()}")
    return 0


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="jobassist", description="Finds jobs, ranks them, tailors your resume and prepares applications. You review and submit.")
    p.add_argument("--version", action="version", version=__version__)
    p.add_argument("-v", "--verbose", action="store_true")
    p.add_argument("--settings", default="config/settings.yaml")
    p.add_argument("--sources", default="config/sources.yaml")
    sub = p.add_subparsers(dest="cmd", required=True)

    def add(name, fn, help, *args):
        s = sub.add_parser(name, help=help)
        for names, kw in args:
            s.add_argument(*names, **kw)
        s.set_defaults(fn=fn)
    jid = (["id"], {"type": int, "help": "job number"})
    ids = (["ids"], {"type": int, "nargs": "*", "help": "job numbers; none means the best ones that are ready"})
    states = [s.value for s in Status]
    add("init", cmd_init, "make your private profile file")
    add("check", cmd_check, "check your setup")
    add("check-sources", cmd_check_sources, "see which job sources still answer")
    add("discover", cmd_discover, "look for jobs now")
    add("rescore", cmd_rescore, "score jobs again after you change your profile")
    add("list", cmd_list, "list jobs, best first", (["--status"], {"choices": states}), (["--min-score"], {"type": float, "default": 0}), (["--limit"], {"type": int, "default": 25}), (["--all"], {"action": "store_true", "help": "include ineligible and suspicious ones"}), (["--each"], {"action": "store_true", "help": "list every posting instead of grouping the same role"}))
    add("show", cmd_show, "explain one job's score", jid)
    add("resume", cmd_resume, "tailor resumes", ids)
    add("apply", cmd_apply, "open and fill applications for you to review", ids, (["--batch"], {"type": int, "choices": range(1, 6), "help": "how many tabs"}))
    add("status", cmd_status, "change a job's status", jid, (["status"], {"choices": states}), (["--note"], {}), (["--follow-up"], {"metavar": "YYYY-MM-DD"}))
    add("outreach", cmd_outreach, "draft a message; nothing is sent", jid, (["kind"], {"choices": ["linkedin", "recruiter", "referral", "follow-up", "cover-letter", "interview"]}), (["--name"], {"help": "who it is for"}))
    add("follow-ups", cmd_followups, "list follow-ups that are due")
    add("dashboard", cmd_dashboard, "rebuild the dashboard", (["--open"], {"action": "store_true"}), (["--public"], {"action": "store_true", "help": "a version with nothing about you in it"}))
    add("export", cmd_export, "write the tracker to a CSV file", (["file"], {"nargs": "?", "default": "private/tracker.csv"}))
    add("schedule", cmd_schedule, "keep running, and look at the set times")
    add("scan", cmd_scan, "look for secrets before you publish", (["--staged"], {"action": "store_true"}))
    add("demo", cmd_demo, "try everything on made-up data, offline", (["--out"], {"default": "demo_output"}))
    return p


def main(argv: list[str] | None = None) -> int:
    for s in (sys.stdout, sys.stderr):
        if hasattr(s, "reconfigure"):
            s.reconfigure(errors="replace")  # older Windows consoles can't show every character
    args = parser().parse_args(argv)
    load_dotenv()
    setup_logging(args.verbose)
    app = None
    try:
        app = App(args)
        return args.fn(app)
    except (ConfigError, TrackerError, ValueError) as e:
        print(f"Error: {e}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130
    except Exception as e:
        from .browser import BrowserError
        if isinstance(e, BrowserError):
            print(f"Error: {e}", file=sys.stderr)
            return 2
        raise
    finally:
        if app and app._tr:
            app._tr.close()
