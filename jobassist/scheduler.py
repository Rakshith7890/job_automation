"""Runs discovery at set times in a set timezone, for as long as it is left running."""
from __future__ import annotations

import logging
import time
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from .config import Schedule
from .tracker import Tracker

log = logging.getLogger(__name__)


def _slots(day, cfg: Schedule) -> list[datetime]:
    tz = ZoneInfo(cfg.timezone)
    out = []
    for t in cfg.times:
        h, m = map(int, t.split(":"))
        # Going through UTC moves a time that daylight saving skips to the next real one
        out.append(datetime(day.year, day.month, day.day, h, m, tzinfo=tz).astimezone(timezone.utc))
    return sorted(out)


def next_run(cfg: Schedule, now: datetime) -> datetime:
    day = now.astimezone(ZoneInfo(cfg.timezone)).date()
    return next(s for d in range(3) for s in _slots(day + timedelta(days=d), cfg) if s > now)


def missed(cfg: Schedule, last: datetime | None, now: datetime) -> datetime | None:
    """The latest time today that has passed without a run, for example while the computer slept."""
    past = [s for s in _slots(now.astimezone(ZoneInfo(cfg.timezone)).date(), cfg) if s <= now]
    return past[-1] if past and (last is None or last < past[-1]) else None


def run_forever(cfg: Schedule, tr: Tracker, job: Callable[[], None], *, clock=lambda: datetime.now(timezone.utc), sleep=time.sleep, stop=lambda: False) -> None:
    while not stop():
        now, last = clock(), tr.meta("last_scheduled_run")
        if slot := missed(cfg, datetime.fromisoformat(last) if last else None, now):
            tr.set_meta("last_scheduled_run", slot.isoformat())  # recorded first, so a crash can't repeat it all day
            try:
                job()
            except Exception as e:
                log.error("This run failed (%s). The next one will still happen.", type(e).__name__)
            continue
        wait = (next_run(cfg, now) - now).total_seconds()
        sleep(max(1.0, min(wait, 60)))  # short naps notice a clock change or waking from sleep
