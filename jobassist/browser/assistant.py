"""Opens an application page in a visible browser, fills what is certain, and hands over to you.

This file never clicks a button, presses Enter, or submits a form. While it fills, submission is also
blocked inside the page, in case the site reacts to typing. You press Next and Submit yourself.
"""
from __future__ import annotations

import logging
import os
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from ..models import Job, Profile
from ..normalize import norm_company, slug
from ..scam import BOARD_HOSTS, host_in, host_of, known_application_host
from .fieldmap import decide, pick_option

log = logging.getLogger(__name__)
SCAN = (Path(__file__).parent / "page.js").read_text("utf-8")
BLOCK = """() => { if (window.__jaStop) return; window.__jaStop = (e) => { e.preventDefault(); e.stopImmediatePropagation(); };
  window.addEventListener('submit', window.__jaStop, true);
  window.__jaReal = [HTMLFormElement.prototype.submit, HTMLFormElement.prototype.requestSubmit];
  HTMLFormElement.prototype.submit = HTMLFormElement.prototype.requestSubmit = function () {}; }"""
UNBLOCK = """() => { if (!window.__jaStop) return; window.removeEventListener('submit', window.__jaStop, true);
  [HTMLFormElement.prototype.submit, HTMLFormElement.prototype.requestSubmit] = window.__jaReal; delete window.__jaStop; }"""
MARK = "(el, c) => { const t = ['file','radio','checkbox'].includes(el.type) ? (el.closest('fieldset,label') || el.parentElement) : el; t.style.outline = `3px solid ${c}`; t.style.outlineOffset = '2px'; }"
GREEN, AMBER, RED = "#2e7d32", "#f9a825", "#c62828"


class BrowserError(Exception):
    pass


@dataclass
class FillReport:
    filled: list[str] = field(default_factory=list)
    yours: list[str] = field(default_factory=list)      # sensitive
    unclear: list[str] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)
    stop: str = ""                                       # why nothing was filled


@dataclass
class PageCheck:
    ok: bool
    problems: list[str]
    text: str = ""


class Assistant:
    """Use as `with Assistant(folder) as a:`. The folder keeps this browser apart from your own."""

    def __init__(self, user_data: Path, headless: bool = False, allow_local: bool = False):
        self.user_data, self.headless, self.allow_local = Path(user_data), headless, allow_local

    def __enter__(self):
        try:
            from playwright.sync_api import Error, sync_playwright
        except ImportError:
            raise BrowserError("Run `pip install playwright` and `playwright install chromium`") from None
        self.Error = Error
        self.user_data.mkdir(parents=True, exist_ok=True)
        self._pw = sync_playwright().start()
        try:
            self.ctx = self._pw.chromium.launch_persistent_context(
                str(self.user_data), headless=self.headless, no_viewport=not self.headless,
                executable_path=os.environ.get("JOBASSIST_BROWSER_PATH") or None)
        except Error as e:
            self._pw.stop()
            raise BrowserError(f"The browser didn't start. Run `playwright install chromium`. ({str(e).splitlines()[0][:160]})") from None
        return self

    def __exit__(self, *exc):
        try:
            self.ctx.close()
        except self.Error:
            pass  # you already closed the window
        self._pw.stop()

    # ------------------------------------------------------------ opening and checking
    def open(self, url: str):
        page = self.ctx.new_page()
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=45_000)
            page.wait_for_timeout(1500)
        except self.Error as e:
            raise BrowserError(f"The page didn't open: {str(e).splitlines()[0][:160]}") from None
        return page

    def _text(self, page) -> str:
        parts = []
        for f in page.frames:
            try:
                parts.append(f.locator("body").inner_text(timeout=4000))
            except self.Error:
                continue
        return "\n".join(parts)

    def _host_ok(self, url: str, job: Job) -> bool:
        if self.allow_local and host_of(url) in ("127.0.0.1", "localhost"):
            return True
        return url.startswith("https://") and known_application_host(url, job.company)

    def verify(self, page, job: Job) -> PageCheck:
        """Is this still the same, open job on a trusted address?"""
        problems, text = [], self._text(page)
        low, title = slug(text), slug(job.title)
        if host_in(host_of(page.url), BOARD_HOSTS):
            problems.append("This is a job board's page. Follow its link to the company's own application, then choose `fill`")
        elif not self._host_ok(page.url, job):
            problems.append(f"The address {host_of(page.url)} is not a known hiring site or the company's own")
        if title not in low:
            words = [w for w in title.split() if len(w) > 2]
            if sum(w in low for w in words) < 0.75 * max(1, len(words)):
                problems.append("The job title isn't on the page")
        if norm_company(job.company) not in low and norm_company(job.company).replace(" ", "") not in slug(page.url).replace(" ", ""):
            problems.append("The company name isn't on the page")
        if job.requisition_id and re.search(r"\b(?:req(?:uisition)?|job)\s*(?:id|number|#)", text, re.I) and slug(job.requisition_id) not in low:
            problems.append(f"The requisition number {job.requisition_id} isn't on the page")
        if re.search(r"no longer (?:accepting|available|open)|position (?:has been|is) (?:filled|closed)|job (?:has expired|not found|is closed)|page (?:you.re looking for|not found)", text, re.I):
            problems.append("The page says the job is closed")
        return PageCheck(not problems, problems, text)

    def human_needed(self, page) -> str:
        """Sign-in pages and robot checks are always yours."""
        for f in page.frames:
            if re.search(r"hcaptcha\.com|recaptcha/(?:api2|enterprise)/bframe|challenges\.cloudflare\.com|arkoselabs", f.url):
                try:
                    if f.frame_element().is_visible():
                        return "There is a robot check on the page. Please complete it yourself"
                except self.Error:
                    continue
            try:
                if any(x.is_visible() for x in f.locator("input[type=password]").all()):
                    return "The page asks you to sign in or make an account. Please do that yourself"
                if any(x.is_visible() for x in f.locator("input[autocomplete=one-time-code]").all()):
                    return "The page asks for a verification code. Please enter it yourself"
            except self.Error:
                continue
        return ""

    # ------------------------------------------------------------ filling
    def fill(self, page, job: Job, p: Profile, resume: Path | None) -> FillReport:
        """Fills certain, empty fields in the current step. Call it again after you move to the next step."""
        rep = FillReport()
        if not self._host_ok(page.url, job):
            rep.stop = f"Nothing was filled, because {host_of(page.url) or 'this page'} is not a known hiring site or the company's own"
            return rep
        if why := self.human_needed(page):
            rep.stop = why
            return rep
        for frame in page.frames:
            # A form is often inside a frame. Only frames on trusted addresses get your details.
            if frame != page.main_frame and not self._host_ok(frame.url, job):
                continue
            try:
                frame.evaluate(BLOCK)
                fields = frame.evaluate(SCAN)
            except self.Error:
                continue
            try:
                self._fill_frame(frame, fields, p, resume, rep)
            finally:
                try:
                    frame.evaluate(UNBLOCK)
                except self.Error:
                    pass
        return rep

    def _fill_frame(self, frame, fields: list[dict], p: Profile, resume: Path | None, rep: FillReport) -> None:
        asked: set[str] = set()
        groups: dict[str, list[dict]] = {}
        for f in fields:
            if f["type"] in ("radio", "checkbox"):
                groups.setdefault(f["name"] or f["group"] or f["ja"], []).append(f)
        for f in fields:
            choice = f["type"] in ("radio", "checkbox")
            if choice:
                mates = groups[f["name"] or f["group"] or f["ja"]]
                if mates[0] is not f:
                    continue
                name = f["group"] or f["label"]
                f = {**f, "options": [m["label"] for m in mates], "filled": any(m["filled"] for m in mates)}
            else:
                mates, name = [], f["label"] or f["placeholder"] or f["name"] or "(no label)"
            name = " ".join(name.split())[:110]
            el = frame.locator(f'[data-ja-id="{f["ja"]}"]')
            d = decide(f, p)
            if f["filled"]:
                continue
            if d.action == "sensitive":
                self._mark(el, RED)
                if name not in asked:
                    rep.yours.append(name)
            elif d.action == "unclear" or (d.action == "upload" and not resume):
                self._mark(el, AMBER)
                if name not in asked:
                    rep.unclear.append(name + (" (required)" if f["required"] else ""))
            else:
                try:
                    done = self._put(frame, el, f, mates, d, resume)
                except self.Error:
                    done = False
                self._mark(el, GREEN if done else AMBER)
                (rep.filled if done else rep.failed).append(name)
            asked.add(name)

    def _put(self, frame, el, f: dict, mates: list[dict], d, resume: Path | None) -> bool:
        if d.action == "upload":
            el.set_input_files(str(resume), timeout=10_000)
            return el.evaluate("e => e.files.length") == 1
        if mates:
            label = pick_option([m["label"] for m in mates], d.value)
            hit = next((m for m in mates if m["label"] == label), None) if label else None
            if not hit:
                return False
            box = frame.locator(f'[data-ja-id="{hit["ja"]}"]')
            box.check(timeout=4000, force=True)
            return box.is_checked()
        if f["type"] == "select":
            opt = pick_option(f["options"], d.value)
            if not opt:
                return False
            el.select_option(label=opt, timeout=4000)
            return True
        el.fill(d.value, timeout=4000)
        if f["combobox"]:
            # A search box with a list: choose an exact entry, or clear it so nothing half-typed is sent
            page = frame.page
            page.wait_for_timeout(700)
            opts = frame.locator("[role=option]:visible")
            names = [" ".join(t.split()) for t in opts.all_inner_texts()]
            opt = pick_option(names, d.value)
            if opt is None:
                el.fill("", timeout=4000)
                return False
            opts.nth(names.index(opt)).click(timeout=4000)
            return True
        return el.input_value() == d.value

    def _mark(self, el, color: str) -> None:
        try:
            el.evaluate(MARK, color)
        except self.Error:
            pass


Ask = Callable[[str], str]
