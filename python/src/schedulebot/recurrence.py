"""Pure occurrence engine: DST-safe recurrence, no DB or Telegram framework imports.

All datetimes are timezone-aware. Occurrences are anchored to the user's
local wall-clock time (time_of_day) and recomputed per occurrence via
zoneinfo, so DST transitions never shift the wall time.
"""

import datetime as dt
from dataclasses import dataclass
from zoneinfo import ZoneInfo

_MAX_CANDIDATES = 5000  # sanity guard; ~13 years of daily steps


@dataclass(frozen=True)
class EventSpec:
    time_of_day: dt.time
    recurrence: str  # "none" | "daily" | "weekly" | "monthly"
    detail: int | None  # weekly: weekday 0=Mon..6=Sun; monthly: day 1..31
    first_fire_utc: dt.datetime  # aware, UTC


def _last_day_of_month(year: int, month: int) -> int:
    if month == 12:
        nxt = dt.date(year + 1, 1, 1)
    else:
        nxt = dt.date(year, month + 1, 1)
    return (nxt - dt.timedelta(days=1)).day


def _clamp_day(detail: int, d: dt.date) -> int:
    return min(detail, _last_day_of_month(d.year, d.month))


def _candidates(spec: EventSpec, tz: ZoneInfo):
    """Yield occurrence fire times (aware, in tz), monotonically increasing.

    The first candidate is first_fire itself; later candidates are derived
    from the user's local wall-clock intent, clamped per month for monthly
    recurrence (no drift across month lengths).
    """
    first_local = spec.first_fire_utc.astimezone(tz)
    tod = spec.time_of_day
    if spec.recurrence == "none":
        yield first_local
        return
    day = first_local.date()
    for _ in range(_MAX_CANDIDATES):
        match = False
        if spec.recurrence == "daily":
            match = True
        elif spec.recurrence == "weekly":
            match = day.weekday() == (spec.detail or 0)
        elif spec.recurrence == "monthly":
            match = day.day == _clamp_day(spec.detail or 1, day)
        else:
            raise ValueError(f"unknown recurrence: {spec.recurrence!r}")
        if match:
            yield dt.datetime.combine(day, tod).replace(tzinfo=tz, fold=0)
        day += dt.timedelta(days=1)


def next_occurrence(
    prev: dt.datetime | None,
    event: EventSpec,
    tz: ZoneInfo,
    after: dt.datetime,
) -> dt.datetime | None:
    """Next occurrence strictly after `after` (aware, in tz), or None.

    `prev` is the previous fire time (if any); candidates at or before it
    are skipped, which keeps monthly clamping anchored to the original
    day-of-month intent.
    """
    for cand in _candidates(event, tz):
        instant = cand.astimezone(dt.timezone.utc)
        if prev is not None and instant <= prev.astimezone(dt.timezone.utc):
            continue
        if instant > after.astimezone(dt.timezone.utc):
            return cand
    return None


def materialize_occurrences(
    event: EventSpec,
    tz: ZoneInfo,
    horizon: dt.datetime,
    existing_fires: list[dt.datetime],
    now: dt.datetime | None = None,
) -> list[dt.datetime]:
    """Occurrence fire times in [now, horizon] not already materialized.

    Idempotent: fires already present in `existing_fires` (compared as
    instants) are skipped. `existing_fires` may be aware or naive (naive
    is assumed UTC). Returns aware datetimes in `tz`.
    """
    if now is None:
        now = dt.datetime.now(dt.timezone.utc)
    # Compare instants, not same-zone wall times: fold=0/fold=1 compare
    # equal under Python datetime despite representing different instants.
    now_utc = now.astimezone(dt.timezone.utc)
    horizon_utc = horizon.astimezone(dt.timezone.utc)
    existing = set()
    for f in existing_fires:
        if f.tzinfo is None:
            f = f.replace(tzinfo=dt.timezone.utc)
        existing.add(f.astimezone(dt.timezone.utc))
    out = []
    for cand in _candidates(event, tz):
        instant = cand.astimezone(dt.timezone.utc)
        if instant > horizon_utc:
            break
        if instant < now_utc or instant in existing:
            continue
        out.append(cand)
    return out