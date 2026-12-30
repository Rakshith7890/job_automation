"""Dashboard, outreach, scheduling, notifications, security and the whole flow."""
import json
import re
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path

import pytest

import jobassist.cli as cli
from conftest import ROOT
from jobassist.analysis import analyze
from jobassist.config import Schedule
from jobassist.dashboard import by_company, stats, write_dashboard
from jobassist.discovery import record
from jobassist.models import Status
from jobassist.notify import compose, notify
from jobassist.outreach import KINDS, draft
from jobassist.scheduler import missed, next_run, run_forever
from jobassist.security import scan
from jobassist.tracker import Tracker

FORM = (Path(__file__).parent / "fixtures/apply.html").read_text()
EVIL = '</script><img src=x onerror="window.hacked=1">'


def data_of(path):
    return json.loads(re.search(r'id="data">(.*?)</script>', path.read_text("utf-8"), re.S)[1])


def test_dashboard_numbers_equal_the_tracker(make_job, tracker, profile, settings, tmp_path):
    ids = [record(make_job(company=c, url=f"https://{c.lower()}.com/{i}", source_id=str(i)), profile, settings, tracker)[0] for i, c in enumerate(["Acme", "Beta", "Gamma"])]
    assert stats(tracker)["conversion"] is None
    for i in ids[:2]:
        tracker.set_status(i, Status.PREPARED)
        tracker.set_status(i, Status.APPLIED, confirmed_by_user=True)
    tracker.set_status(ids[0], Status.INTERVIEW)
    tracker.set_status(ids[0], Status.REJECTED)
    s = stats(tracker)
    assert (s["discovered"], s["prepared"], s["applied"], s["interviews"], s["offers"], s["conversion"], s["fresh"]) == (3, 2, 2, 1, 0, 0.5, 3)
    assert ["Acme", 1, 1, 1, 0, 1] in by_company(tracker)
    d = data_of(write_dashboard(tracker, tmp_path / "d.html"))
    assert dict(d["tiles"])["Applications submitted"] == 2 and len(d["jobs"]) == 3


def test_public_dashboard_has_nothing_about_you(make_job, tracker, profile, settings, tmp_path):
    jid, _ = record(make_job(), profile, settings, tracker)
    tracker.note(jid, "my private note")
    tracker.set_status(jid, Status.APPLIED, confirmed_by_user=True)
    text = write_dashboard(tracker, tmp_path / "p.html", public=True).read_text("utf-8")
    d = data_of(tmp_path / "p.html")
    assert "private note" not in text and not {"status", "score", "notes", "resume", "reasons", "missing", "id"} & set(d["jobs"][0]) and not d["companies"]


@pytest.fixture
def chrome(tmp_path):
    import os
    from jobassist.browser import Assistant, BrowserError
    try:
        a = Assistant(tmp_path / "bb", headless=True).__enter__()
    except BrowserError as e:
        if os.environ.get("REQUIRE_BROWSER"):
            raise
        pytest.skip(str(e))
    yield a
    if a._pw:
        a.__exit__()


@pytest.fixture
def needs_chrome(chrome):
    """Skips without a browser, then closes this one: the app opens its own."""
    chrome.__exit__()
    chrome._pw = None


def test_dashboard_works_in_a_browser(chrome, make_job, tracker, profile, settings, tmp_path):
    record(make_job(title=f"Data Scientist {EVIL}", description=EVIL), profile, settings, tracker)
    record(make_job(title="Data Engineer", company="Beta", url="https://beta.com/1"), profile, settings, tracker)
    page, errors = chrome.ctx.new_page(), []
    page.set_default_timeout(4000)
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(write_dashboard(tracker, tmp_path / "d.html").as_uri())
    assert page.locator("#rows tr").count() == 2 and page.evaluate("window.hacked") is None and page.locator("#rows img").count() == 0
    page.locator(".filters label", has_text="Company").locator("select").select_option("Beta")
    assert page.locator("#rows tr").count() == 1 and "1 of 2" in page.locator("#count").inner_text()
    page.get_by_role("button", name="Clear filters").click()
    page.get_by_role("button", name="Company", exact=True).click()
    assert page.locator("#rows tr").first.locator("td").nth(2).inner_text() == "Acme"
    with page.expect_download() as d:
        page.get_by_role("button", name="Download these as CSV").click()
    assert Path(d.value.path()).read_text("utf-8-sig").startswith("id,title,company") and not errors


@pytest.mark.parametrize("kind", KINDS)
def test_drafts_are_specific_and_true(kind, profile, make_job):
    job = make_job()
    t = draft(kind, profile, job, analyze(job.description, job.title), "Sam")
    assert "Data Scientist" in t and "Acme" in t
    if kind == "linkedin":
        assert len(t) <= 300
    elif kind != "interview":
        assert t.startswith("Subject: ") and "Jordan Example" in t


T = Schedule()


def at(s):
    return datetime.fromisoformat(s).astimezone(timezone.utc)


def test_times_follow_eastern_time_through_daylight_saving():
    assert next_run(T, at("2026-12-29T09:00:00-05:00")) == at("2026-12-29T10:00:00-05:00")
    assert next_run(T, at("2026-12-29T10:00:00-05:00")) == at("2026-12-29T12:00:00-05:00")
    assert next_run(T, at("2026-12-29T13:00:00-05:00")) == at("2026-12-30T10:00:00-05:00")
    assert next_run(T, at("2027-03-13T13:00:00-05:00")) == at("2027-03-14T10:00:00-04:00")


def test_missed_runs_happen_once():
    now = at("2026-12-29T12:30:00-05:00")
    assert missed(T, None, now) == at("2026-12-29T12:00:00-05:00")
    assert missed(T, at("2026-12-29T12:00:00-05:00"), now) is None
    assert missed(T, None, at("2026-12-29T08:00:00-05:00")) is None


def test_scheduler_survives_a_failed_run(tracker):
    times = iter([at("2026-12-29T10:00:01-05:00"), at("2026-12-29T10:00:02-05:00"), at("2026-12-29T12:00:01-05:00"), at("2026-12-29T12:00:02-05:00")])
    ran, turns = [], []

    def job():
        ran.append(1)
        raise RuntimeError
    run_forever(T, tracker, job, clock=lambda: next(times), sleep=lambda s: None, stop=lambda: turns.append(1) or len(turns) > 4)
    assert len(ran) == 2


def test_each_match_is_announced_once(make_job, tracker, profile, settings, capsys):
    jid, _ = record(make_job(), profile, settings, tracker)
    assert "1 new strong match" in notify(tracker, settings.notifications, "2026-12-29")
    assert notify(tracker, settings.notifications, "2026-12-29") is None
    tracker.set_follow_up(jid, "2026-12-29")
    assert compose(tracker, "2026-12-28") is None and "follow-up" in compose(tracker, "2026-12-30")[0]


def test_email_is_off_by_default_and_failure_is_not_fatal(make_job, tracker, profile, settings, monkeypatch):
    assert not settings.notifications.email.enabled
    settings.notifications.console, settings.notifications.email.enabled = False, True
    for k in ("SMTP_HOST", "SMTP_USER"):
        monkeypatch.delenv(k, raising=False)
    record(make_job(), profile, settings, tracker)
    notify(tracker, settings.notifications, "2026-12-29")
    assert compose(tracker, "2026-12-29")  # it is still waiting to be announced


@pytest.fixture
def repo(tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    return tmp_path


def test_scan_finds_secrets_and_private_files(repo):
    (repo / "a.py").write_text("KEY = 'AKIA" + "ABCDEFGHIJKLMNOP'\nprint(1)\n")
    (repo / ".env").write_text("X=1")
    (repo / "private").mkdir()
    (repo / "private/profile.yaml").write_text((ROOT / "config/profile.example.yaml").read_text().replace("jordan@example.com", "real@person.net"))
    (repo / "notes.md").write_text("write to real@person.net")
    found = scan(repo)
    assert len([x for x in found if "AWS" in x]) == 1 and any(x.startswith(".env:") for x in found) and any("your email" in x for x in found)
    assert not any("AKIA" in x or "real@" in x for x in found)
    subprocess.run(["git", "-C", str(repo), "add", "a.py"], check=True)
    (repo / "a.py").write_text("clean")
    assert any("AWS" in x for x in scan(repo, staged=True))


def test_this_project_is_clean():
    assert scan(ROOT) == []


def test_private_files_are_ignored_by_git():
    for f in (".env", "private/profile.yaml", "private/jobs.db", "private/resumes/x.pdf", "demo_output/dashboard.html", "config/settings.local.yaml"):
        assert subprocess.run(["git", "-C", str(ROOT), "check-ignore", "-q", f]).returncode == 0, f


@pytest.fixture
def home(tmp_path, monkeypatch):
    """A fresh install with a filled-in profile."""
    monkeypatch.chdir(tmp_path)
    (tmp_path / "config").mkdir()
    for f in ("settings.yaml", "sources.yaml", "profile.example.yaml"):
        (tmp_path / "config" / f).write_text((ROOT / "config" / f).read_text())
    assert cli.main(["init"]) == 0
    p = tmp_path / "private/profile.yaml"
    return p


def seed(home, job):
    from jobassist.config import load_profile, load_settings
    t = Tracker("private/jobs.db")
    jid, _ = record(job, load_profile(home), load_settings(), t)
    t.close()
    return jid


def test_example_person_cannot_apply(home, make_job, capsys):
    seed(home, make_job())
    assert cli.main(["apply"]) == 2 and "made-up person" in capsys.readouterr().err


def run_apply(home, make_job, monkeypatch, html, answers):
    """Serves a page at a real-looking address, with no network, and types `answers` at the prompts."""
    import jobassist.browser as jb
    home.write_text(home.read_text().replace("jordan@example.com", "jordan@person.test"))
    jid, sent = seed(home, make_job()), []

    class Local(jb.Assistant):
        def __init__(self, folder):
            super().__init__(folder, headless=True)

        def __enter__(self):
            super().__enter__()

            def answer(route):
                sent.append(route.request.url)
                route.fulfill(content_type="text/html", body=html)
            self.ctx.route("**/*", answer)
            return self
    monkeypatch.setattr(jb, "Assistant", Local)
    todo = iter(answers)
    monkeypatch.setattr("builtins.input", lambda prompt="": next(todo))
    assert cli.main(["apply", str(jid)]) == 0
    t = Tracker("private/jobs.db")
    row = t.get(jid)
    out = row, t.resumes(jid), sent, [e["to_status"] for e in t.events(jid)]
    t.close()
    return out


latex = pytest.mark.skipif(not shutil.which("pdflatex"), reason="LaTeX is not installed")


@latex
def test_whole_flow_prepares_then_waits_for_you(home, make_job, monkeypatch, needs_chrome, capsys):
    row, resumes, sent, history = run_apply(home, make_job, monkeypatch, FORM, ["fill", "submitted", "no", "submitted", "yes", "done"])
    assert row.status is Status.APPLIED and row.follow_up
    assert history == ["Discovered", "Shortlisted", "Resume generated", "Application prepared", "Applied"]
    assert len(resumes) == 1 and Path(resumes[0]["pdf"]).exists() and Path(resumes[0]["tex"]).exists()
    assert not any("submitted" in u for u in sent)
    out = capsys.readouterr().out
    assert "Yours to answer" in out and "sponsorship" in out and "Not marked." in out
    assert Path("private/tracker.csv").exists() and cli.main(["apply", str(row.id)]) == 0 and "already applied" in capsys.readouterr().out


def test_live_page_can_rule_a_job_out(home, make_job, monkeypatch, needs_chrome, capsys):
    row, resumes, _, _ = run_apply(home, make_job, monkeypatch, FORM.replace("Requirements: Python.", "We are unable to sponsor visas."), [])
    assert row.status is Status.INELIGIBLE and not resumes and "Stopped after reading the live page" in capsys.readouterr().out


def test_demo_runs_offline(home, capsys, tmp_path):
    (tmp_path / "demo").mkdir()
    (tmp_path / "demo/jobs.json").write_text((ROOT / "demo/jobs.json").read_text())
    assert cli.main(["demo"]) == 0 and cli.main(["demo"]) == 0
    out = capsys.readouterr().out
    assert "7 jobs, 2 strong" in out and "Suspicious" in out
    (tmp_path / "mine").mkdir()
    (tmp_path / "mine/file").touch()
    assert cli.main(["demo", "--out", "mine"]) == 2


def test_status_commands(home, make_job, monkeypatch, capsys):
    jid = str(seed(home, make_job()))
    monkeypatch.setattr("builtins.input", lambda p="": "no")
    cli.main(["status", jid, "Applied"])
    assert cli.main(["show", jid]) == 0 and "Applied" not in capsys.readouterr().out.split("History")[-1]
    for c in (["list"], ["rescore"], ["dashboard", "--public"], ["export", "x.csv"], ["follow-ups"], ["check"], ["outreach", jid, "linkedin"]):
        assert cli.main(c) == 0, c
    assert cli.main(["resume", jid]) == (0 if shutil.which("pdflatex") else 1)
    assert cli.main(["show", "999"]) == 2


def test_list_groups_the_same_role(home, make_job, capsys):
    from jobassist.cli import _same_role
    a, b = (make_job(source_id=str(i), title=f"Technician - {c}", company="Acme", location=c, url=f"https://acme.com/{i}") for i, c in enumerate(("Austin, TX", "Reno, NV")))
    assert _same_role(a) == _same_role(b) == ("acme", "technician")
    assert _same_role(make_job(title="Technician - Afton, TX", company="Acme", location="TBD")) == ("acme", "technician")
    assert _same_role(make_job(title="Senior Technician", company="Acme")) != _same_role(a)
    seed(home, a), seed(home, b)
    capsys.readouterr()
    assert cli.main(["list", "--all"]) == 0 and "1 more like it" in capsys.readouterr().out
    assert cli.main(["list", "--all", "--each"]) == 0 and "more like it" not in capsys.readouterr().out
