"""Calendar and durable settings for the mailbox working schedule."""

import calendar
import sys
import json
import os
import re
import stat
import tempfile
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo

CONFIG = '.mailbox-working-time.json'
DEFAULT = '08:00-12:00,13:00-17:00'
ZONE = 'Europe/Sofia'
LIMIT = 65536
# Bulgarian Council of Ministers, 19 November 2025: euro changeover.
SPECIAL_NONWORKING = frozenset({date(2025, 12, 31), date(2026, 1, 2)})
CLOSED = 'Mailbox work is paused outside scheduled working time.'
INVALID = 'Mailbox working time is unavailable. Check the schedule settings.'


def parse_windows(value):
    if not isinstance(value, str) or len(value) > 160:
        raise ValueError(INVALID)
    if value == 'off':
        return ()
    result = []
    for window in value.split(','):
        match = re.fullmatch(r'([01][0-9]|2[0-3]):([0-5][0-9])-([01][0-9]|2[0-4]):([0-5][0-9])', window)
        if not match:
            raise ValueError(INVALID)
        a, b, c, d = map(int, match.groups())
        start, end = a * 60 + b, c * 60 + d
        if start >= end or end > 1440 or (result and start < result[-1][1]):
            raise ValueError(INVALID)
        result.append((start, end))
    return tuple(result)


def local_date(value):
    day = date.fromisoformat(value)
    if day.isoformat() != value:
        raise ValueError(INVALID)
    return day


def month_days(value):
    if not re.fullmatch(r'[0-9]{4}-[0-9]{2}', value):
        raise ValueError(INVALID)
    first = date.fromisoformat(value + '-01')
    return [first.replace(day=day) for day in range(1, calendar.monthrange(first.year, first.month)[1] + 1)]


@lru_cache(maxsize=8)
def holidays(year):
    """Ordinary nationwide nonworking holidays under Bulgarian Labour Code Art. 154."""
    fixed = {(1, 1), (3, 3), (5, 1), (5, 6), (5, 24), (9, 6), (9, 22), (12, 24), (12, 25), (12, 26)}
    fixed_days = {date(year, month, day) for month, day in fixed}
    # Orthodox Easter: Julian computus with the Julian-to-Gregorian calendar offset.
    d = (19 * (year % 19) + 15) % 30
    e = (2 * (year % 4) + 4 * (year % 7) - d + 34) % 7
    n = d + e + 114
    julian = date(year, n // 31, n % 31 + 1)
    easter = julian + timedelta(days=year // 100 - year // 400 - 2)
    closed = fixed_days | {easter + timedelta(days=offset) for offset in (-2, -1, 0, 1)}
    for weekend in sorted(day for day in fixed_days if day.weekday() >= 5):
        day = weekend + timedelta(days=1)
        while day.weekday() >= 5 or day in closed:
            day += timedelta(days=1)
        closed.add(day)
    return frozenset(closed)


def workday(day):
    previous = holidays(day.year - 1) if day.year > 1 else frozenset()
    return day.weekday() < 5 and day not in (previous | holidays(day.year) | SPECIAL_NONWORKING)


@dataclass(frozen=True)
class Schedule:
    enabled: bool = False
    windows: str = DEFAULT
    months: dict = field(default_factory=dict)
    days: dict = field(default_factory=dict)

    def intervals(self, day):
        # Off can be set on any date, but cannot turn a holiday/weekend into a workday.
        if not workday(day):
            return ()
        return parse_windows(self.days.get(day.isoformat(), self.months.get(day.isoformat()[:7], self.windows)))

    def active(self, when):
        if not self.enabled:
            return True
        local = when.astimezone(ZoneInfo(ZONE))
        minute = local.hour * 60 + local.minute
        return any(start <= minute < end for start, end in self.intervals(local.date()))


def read_private(path):
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return None
    with os.fdopen(fd, 'rb') as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise ValueError(INVALID)
        raw = stream.read(LIMIT + 1)
    if len(raw) > LIMIT:
        raise ValueError(INVALID)
    return json.loads(raw)


def write_private(path, data):
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, encoding='utf-8', mode='w',
                                         prefix='.working-time-', delete=False) as stream:
            temporary = Path(stream.name)
            json.dump(data, stream, sort_keys=True)
            stream.flush()
            os.fsync(stream.fileno())
            if stream.tell() > LIMIT:
                raise ValueError(INVALID)
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def read_schedule(root):
    path = root / CONFIG
    raw = read_private(path)
    if raw is None and not os.path.lexists(path):
        return Schedule()
    if not isinstance(raw, dict) or set(raw) != {'enabled', 'windows', 'months', 'days'}:
        raise ValueError(INVALID)
    if type(raw['enabled']) is not bool or not parse_windows(raw['windows']):
        raise ValueError(INVALID)
    for name, check in (('months', month_days), ('days', local_date)):
        if not isinstance(raw[name], dict):
            raise ValueError(INVALID)
        for key, value in raw[name].items():
            check(key)
            parse_windows(value)
    return Schedule(**raw)


def hold_reason(root, when=None):
    """A missing configuration preserves behavior; an invalid one fails closed."""
    try:
        schedule = read_schedule(root)
        return None if schedule.active(when or datetime.now(timezone.utc)) else CLOSED
    except (OSError, ValueError, TypeError, RecursionError, KeyError, OverflowError):
        return INVALID

if __name__ == '__main__':
    # Native listeners use this read-only check. No configured schedule is open.
    sys.exit(0 if len(sys.argv) == 2 and hold_reason(Path(sys.argv[1])) is None else 1)
