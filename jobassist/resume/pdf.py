"""Runs LaTeX safely and checks the PDF that comes out."""
from __future__ import annotations

import io
import os
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

from pypdf import PdfReader


class ResumeError(Exception):
    pass


INSTALL = ("LaTeX is not installed, so no PDF can be made. Windows: install MiKTeX (miktex.org). "
           "macOS: `brew install --cask mactex-no-gui`. Ubuntu: `sudo apt install texlive-latex-extra lmodern`.")


def engine() -> str | None:
    return shutil.which("pdflatex")


def compile_pdf(source: str) -> tuple[bytes, str]:
    exe = engine()
    if not exe:
        raise ResumeError(INSTALL)
    with tempfile.TemporaryDirectory(prefix="jobassist-") as d:
        Path(d, "resume.tex").write_text(source, encoding="utf-8")
        env = {**os.environ, "openin_any": "p", "openout_any": "p", "max_print_line": "10000"}  # no files outside the folder
        try:
            r = subprocess.run([exe, "-no-shell-escape", "-interaction=nonstopmode", "-halt-on-error", "resume.tex"], cwd=d, env=env, capture_output=True, timeout=180, stdin=subprocess.DEVNULL)
        except subprocess.TimeoutExpired:
            raise ResumeError("LaTeX took too long") from None
        pdf = Path(d, "resume.pdf")
        logf = Path(d, "resume.log")
        log = logf.read_text("utf-8", errors="replace") if logf.exists() else r.stdout.decode("utf-8", "replace")
        if r.returncode or not pdf.exists():
            why = next((x[2:] for x in log.splitlines() if x.startswith("! ")), "unknown error")
            raise ResumeError(f"LaTeX could not build the resume: {why[:200]}")
        return pdf.read_bytes(), log


def _squash(s: str) -> str:
    return re.sub(r"[\s'\"`\u2018\u2019\u201c\u201d]+", "", s).lower()


@dataclass
class PdfInfo:
    pages: int
    text: str
    overflow_pt: float
    letter: bool
    page_lines: list[int]
    length: float = 1.0  # in pages: 1.5 means the text ends halfway down the second page

    def lines_after(self, page: int) -> int:
        return sum(self.page_lines[page:])

    def problems(self, must_contain: list[str]) -> list[str]:
        out = []
        flat = _squash(self.text)
        lost = [x for x in must_contain if _squash(x) not in flat]
        if lost:
            out.append(f"some text can't be read back out of the PDF, starting with “{lost[0][:60]}”")
        heads = [flat.find(h) for h in ("summary", "skills")]
        if -1 in heads or heads != sorted(heads):
            out.append("its section headings are missing or out of order")
        if self.overflow_pt > 3:
            out.append(f"a line runs {self.overflow_pt:.0f} points past the margin")
        if not self.letter:
            out.append("its page size is not US Letter")
        return out


def inspect_pdf(pdf: bytes, log: str = "") -> PdfInfo:
    r = PdfReader(io.BytesIO(pdf))
    over = max((float(x) for x in re.findall(r"Overfull \\hbox \(([\d.]+)pt too wide\)", log)), default=0.0)
    box = r.pages[0].mediabox
    texts = [p.extract_text() for p in r.pages]
    ys: list[float] = []
    r.pages[-1].extract_text(visitor_text=lambda t, cm, tm, font, size: ys.append(cm[1] * tm[4] + cm[3] * tm[5] + cm[5]) if t.strip() else None)
    top, bottom = float(box.height) - 36, 36.0  # inside the half-inch margins
    used = min(1.0, max(0.0, (top - min(ys)) / (top - bottom))) if ys else 0.0
    return PdfInfo(len(texts), "\n".join(texts), over, abs(box.width - 612) < 1 and abs(box.height - 792) < 1, [len(t.splitlines()) for t in texts], len(texts) - 1 + used)
