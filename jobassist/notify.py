"""Tells you about strong new matches and follow-ups that are due."""
from __future__ import annotations

import logging
import os
import platform
import shutil
import smtplib
import ssl
import subprocess
from email.message import EmailMessage

from .config import Notifications
from .models import Safety
from .tracker import Tracker

log = logging.getLogger(__name__)


def compose(tr: Tracker, today: str) -> tuple[str, str, list[int]] | None:
    """A title, a body and the ids of the matches in it. Each match is announced once."""
    strong = [r for r in tr.rows() if r.match and r.match.category == "Strong match" and not r.notified and r.status.value in ("Discovered", "Shortlisted")
              and r.scam and r.scam.safety is not Safety.SUSPICIOUS]
    due = tr.due_follow_ups(today)
    if not strong and not due:
        return None
    bits = ([f"{len(strong)} new strong match{'es' if len(strong) != 1 else ''}"] if strong else []) + ([f"{len(due)} follow-up{'s' if len(due) != 1 else ''} due"] if due else [])
    lines = [f"#{r.id} {r.job.title} at {r.job.company} ({r.match.score:g})" for r in strong[:10]] + [f"Follow up: #{r.id} {r.job.title} at {r.job.company}" for r in due[:10]]
    return " and ".join(bits), "\n".join(lines), [r.id for r in strong]


def _desktop(title: str, body: str) -> None:
    """Text is passed as data, never as part of a command, because job titles come from strangers."""
    system = platform.system()
    if system == "Darwin":
        cmd, env = ["osascript", "-e", "on run argv", "-e", "display notification (item 2 of argv) with title (item 1 of argv)", "-e", "end run", title, body], None
    elif system == "Windows":
        ps = ("Add-Type -AssemblyName System.Windows.Forms; $n = New-Object System.Windows.Forms.NotifyIcon; $n.Icon = [System.Drawing.SystemIcons]::Information; "
              "$n.Visible = $true; $n.ShowBalloonTip(10000, $env:JA_TITLE, $env:JA_BODY, 'Info'); Start-Sleep 6; $n.Dispose()")
        cmd, env = ["powershell", "-NoProfile", "-Command", ps], {**os.environ, "JA_TITLE": title, "JA_BODY": body}
    elif shutil.which("notify-send"):
        cmd, env = ["notify-send", "--", title, body], None
    else:
        raise OSError("notify-send is not installed")
    subprocess.run(cmd, env=env, check=True, timeout=30, capture_output=True)


def _email(title: str, body: str) -> None:
    need = {k: os.environ.get(k, "") for k in ("SMTP_HOST", "SMTP_USER", "SMTP_PASSWORD", "NOTIFY_EMAIL_TO")}
    if lacking := [k for k, v in need.items() if not v]:
        raise OSError(f"{', '.join(lacking)} missing from .env")
    m = EmailMessage()
    m["Subject"], m["From"], m["To"] = " ".join(title.split()), need["SMTP_USER"], need["NOTIFY_EMAIL_TO"]
    m.set_content(body)
    with smtplib.SMTP(need["SMTP_HOST"], int(os.environ.get("SMTP_PORT") or 587), timeout=30) as s:
        s.starttls(context=ssl.create_default_context())
        s.login(need["SMTP_USER"], need["SMTP_PASSWORD"])
        s.send_message(m)


def notify(tr: Tracker, cfg: Notifications, today: str) -> str | None:
    msg = compose(tr, today)
    if not msg:
        return None
    title, body, ids = msg
    sent = False
    for on, name, fn in ((cfg.console, "console", lambda t, b: print(f"\n{t}\n{b}")), (cfg.desktop, "desktop", _desktop), (cfg.email.enabled, "email", _email)):
        if on:
            try:
                fn(title, body)
                sent = True
            except (OSError, subprocess.SubprocessError, smtplib.SMTPException) as e:
                log.warning("The %s notification failed: %s", name, e if isinstance(e, OSError) else type(e).__name__)
    if sent:
        tr.mark_notified(ids)
    return title
