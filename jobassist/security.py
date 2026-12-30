"""Looks for secrets and private data in the files Git would publish."""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

from .config import ConfigError, load_profile

SECRETS = {
    "Anthropic key": r"sk-ant-[\w-]{20,}", "OpenAI-style key": r"\bsk-(?:proj-)?[A-Za-z0-9]{32,}", "AWS key": r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b", "GitHub token": r"\bgh[pousr]_[A-Za-z0-9]{30,}|github_pat_\w{40,}",
    "Google key": r"\bAIza[\w-]{35}", "Slack token": r"\bxox[abprs]-[\w-]{10,}", "private key": r"-----BEGIN (?:[A-Z]+ )?PRIVATE KEY-----",
    "password": r"(?i)^\s*(?:export\s+)?[\w.]*(?:password|passwd|secret|api_?key|token)[\w.]*\s*[=:]\s*['\"]?(?!\$|<|\{|none|null|true|false|your|os\.|x{3})[^\s'\"#,(){}]{8,}",
}
FORBIDDEN = re.compile(r"(^|/)(private|browser-profile|demo_output)/|(^|/)\.env(\.(?!example$)[^/]*)?$|(^|/)profile\.ya?ml$|\.local\.ya?ml$|\.(db|sqlite3?|pdf)(-\w+)?$|(^|/)(cookies|storage_state)[^/]*\.json$")


def git_files(root: Path, staged: bool) -> list[str]:
    cmd = ["git", "-C", str(root)] + (["diff", "--cached", "--name-only", "--diff-filter=ACMR", "-z"] if staged else ["ls-files", "-z", "--cached", "--others", "--exclude-standard"])
    try:
        return [x for x in subprocess.run(cmd, capture_output=True, check=True).stdout.decode("utf-8", "replace").split("\0") if x]
    except (OSError, subprocess.CalledProcessError):
        raise ConfigError("This folder is not a Git repository, so there is nothing to scan") from None


def _content(root: Path, name: str, staged: bool) -> str:
    if staged:  # what will be committed can differ from the file on disk
        return subprocess.run(["git", "-C", str(root), "show", f":{name}"], capture_output=True).stdout.decode("utf-8", "replace")
    f = root / name
    return f.read_text("utf-8", errors="replace") if f.is_file() and f.stat().st_size < 5_000_000 else ""


def _personal(profile: Path) -> dict[str, str]:
    if not profile.exists():
        return {}
    c = load_profile(profile).contact
    return {k: v for k, v in {"your email": c.email, "your phone number": c.phone, "your LinkedIn address": c.linkedin}.items() if len(v) > 6}


def scan(root: str | Path = ".", staged: bool = False, profile: str | Path = "private/profile.yaml") -> list[str]:
    """Problems found, each naming the file and line but never the secret itself."""
    root, out = Path(root), []
    mine = _personal(root / profile)
    example = root / "config" / "profile.example.yaml"
    if example.exists():
        made_up = example.read_text("utf-8")
        mine = {k: v for k, v in mine.items() if v not in made_up}
    for name in git_files(root, staged):
        if FORBIDDEN.search(name):
            out.append(f"{name}: this kind of file is private and must not be in Git")
            continue
        for n, line in enumerate(_content(root, name, staged).splitlines(), 1):
            out += [f"{name}:{n}: looks like a {k}" for k, rx in SECRETS.items() if re.search(rx, line)]
            out += [f"{name}:{n}: contains {k}" for k, v in mine.items() if v in line]
    return out
