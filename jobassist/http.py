"""A polite web client: retries, a pause between calls to one host, a size limit and a blocklist."""
from __future__ import annotations

import logging
import random
import time
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser

import requests

log = logging.getLogger(__name__)
BLOCKED = ("linkedin.com", "indeed.com", "glassdoor.com", "ziprecruiter.com")  # they don't permit automated reading
AGENT = "jobassist/0.1 (personal job search tool)"
MAX_BYTES = 30_000_000


class SourceError(Exception):
    pass


class RateLimited(SourceError):
    """The site asked for fewer requests. The caller should stop, not move on to the next page."""


class Http:
    def __init__(self, pause: float = 1.0, retries: int = 3, timeout: float = 25, session=None, sleep=time.sleep):
        self.s = session or requests.Session()
        self.s.headers.update({"User-Agent": AGENT, "Accept": "application/json, text/html;q=0.8"})
        self.pause, self.retries, self.timeout, self.sleep = pause, retries, timeout, sleep
        self._last: dict[str, float] = {}
        self._robots: dict[str, RobotFileParser] = {}

    def _allowed(self, url: str) -> str:
        host = (urlsplit(url).hostname or "").lower()
        if urlsplit(url).scheme != "https":
            raise SourceError(f"{host or url} is not an https address")
        if any(host == b or host.endswith("." + b) for b in BLOCKED):
            raise SourceError(f"{host} does not allow automated reading, so it is blocked")
        return host

    def request(self, method: str, url: str, **kw) -> requests.Response:
        host = self._allowed(url)
        why = ""
        for attempt in range(self.retries):
            gap = self.pause - (time.monotonic() - self._last.get(host, -1e9))
            if gap > 0:
                self.sleep(gap)
            self._last[host] = time.monotonic()
            wait = 2 ** attempt + random.random()
            try:
                r = self.s.request(method, url, timeout=self.timeout, stream=True, **kw)
                self._allowed(r.url or url)
                if r.status_code == 429 or r.status_code >= 500:
                    why = f"HTTP {r.status_code}"
                    after = r.headers.get("Retry-After", "")
                    wait = min(float(after), 60) if after.isdigit() else wait
                elif r.status_code >= 400:
                    raise SourceError(f"{host} answered HTTP {r.status_code}")
                else:
                    body = bytearray()
                    for chunk in r.iter_content(65536):
                        body += chunk
                        if len(body) > MAX_BYTES:
                            raise SourceError(f"{host} sent too much data")
                    r._content = bytes(body)
                    return r
            except requests.RequestException as e:
                why = type(e).__name__
            if attempt < self.retries - 1:
                log.info("%s: %s, trying again", host, why)
                self.sleep(wait)
        kind = RateLimited if why == "HTTP 429" else SourceError
        raise kind(f"{host} did not answer after {self.retries} tries ({why})")

    def json(self, url: str, method: str = "GET", **kw):
        r = self.request(method, url, **kw)
        try:
            return r.json()
        except ValueError:
            raise SourceError(f"{urlsplit(url).hostname} did not send valid JSON") from None

    def page(self, url: str) -> str:
        """An ordinary web page, read only if the site's robots.txt allows it."""
        host = self._allowed(url)
        if host not in self._robots:
            rp = RobotFileParser()
            try:
                rp.parse(self.request("GET", f"https://{host}/robots.txt").text.splitlines())
            except SourceError as e:
                if "HTTP 404" not in str(e) and "HTTP 410" not in str(e):
                    raise SourceError(f"{host}: could not read robots.txt, so its pages were not read") from None
                rp.parse([])
            self._robots[host] = rp
        if not self._robots[host].can_fetch(AGENT, url):
            raise SourceError(f"{host} asks automated readers not to open this page")
        return self.request("GET", url).text
