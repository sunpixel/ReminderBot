"""Tests for the pure recurrence/occurrence engine (DST-safe)."""

import datetime as dt
from zoneinfo import ZoneInfo

import pytest

from schedulebot.recurrence import EventSpec, materialize_occurrences, next_occurrence

BERLIN = ZoneInfo("Europe/Berlin")
UTC = dt.timezone.utc


def _spec(first_fire_utc, recurrence="none", detail=None, tod=dt.time(9, 0)):
    return EventSpec(
        time_of_day=tod,
        recurrence=recurrence,
        detail=detail,
        first_fire_utc=first_fire_utc,
    )


def _berlin_first(y, m, d, hh=9, mm=0):
    """First fire as aware UTC built from a Berlin wall-clock time."""
    local = dt.datetime(y, m, d, hh, mm, tzinfo=BERLIN)
    return local.astimezone(UTC)


# --- one-time -------------------------------------------------------------


def test_one_time_fires_exactly_once_at_first_fire():
    first = _berlin_first(2026, 12, 20, 14, 30)
    spec = _spec(first)
    nxt = next_occurrence(None, spec, BERLIN, after=first - dt.timedelta(hours=1))
    assert nxt is not None
    assert nxt == dt.datetime(2026, 12, 20, 14, 30, tzinfo=BERLIN)
    # after the single occurrence there is nothing
    assert next_occurrence(nxt, spec, BERLIN, after=nxt) is None


# --- daily ----------------------------------------------------------------


def test_daily_fires_every_day_at_local_wall_time():
    first = _berlin_first(2026, 12, 1, 9, 0)
    spec = _spec(first, "daily")
    after = dt.datetime(2026, 12, 3, 12, 0, tzinfo=BERLIN)
    nxt = next_occurrence(None, spec, BERLIN, after=after)
    assert nxt == dt.datetime(2026, 12, 4, 9, 0, tzinfo=BERLIN)


def test_daily_across_spring_forward_dst():
    # Berlin springs forward 2026-03-29 (02:00 -> 03:00)
    first = _berlin_first(2026, 3, 27, 9, 0)
    spec = _spec(first, "daily")
    fires = materialize_occurrences(
        spec, BERLIN, horizon=dt.datetime(2026, 4, 1, 23, 59, tzinfo=BERLIN),
        existing_fires=[], now=_berlin_first(2026, 3, 27, 0, 0),
    )
    dates = [f.date() for f in fires]
    assert dates == [dt.date(2026, 3, 27), dt.date(2026, 3, 28),
                     dt.date(2026, 3, 29), dt.date(2026, 3, 30),
                     dt.date(2026, 3, 31), dt.date(2026, 4, 1)]
    # every fire is still 09:00 local; offsets differ around the transition
    offsets = {f.utcoffset() for f in fires}
    assert offsets == {dt.timedelta(hours=1), dt.timedelta(hours=2)}
    for f in fires:
        assert (f.hour, f.minute) == (9, 0)


def test_daily_across_fall_back_dst_ambiguous_hour_fires_once():
    # Berlin falls back 2026-10-25 (03:00 -> 02:00): 02:30 is ambiguous
    first = _berlin_first(2026, 10, 24, 2, 30)
    spec = _spec(first, "daily", tod=dt.time(2, 30))
    fires = materialize_occurrences(
        spec, BERLIN, horizon=dt.datetime(2026, 10, 27, 23, 59, tzinfo=BERLIN),
        existing_fires=[], now=_berlin_first(2026, 10, 24, 0, 0),
    )
    dates = [f.date() for f in fires]
    # exactly one fire per calendar day, including the ambiguous day
    assert dates == [dt.date(2026, 10, 24), dt.date(2026, 10, 25),
                     dt.date(2026, 10, 26), dt.date(2026, 10, 27)]


# --- weekly ---------------------------------------------------------------


def test_weekly_picks_next_matching_weekday():
    # 2026-12-07 is a Monday; detail 0 = Monday
    first = _berlin_first(2026, 12, 7, 9, 0)
    spec = _spec(first, "weekly", detail=0)
    # Wednesday after Monday's fire -> following Monday
    after = dt.datetime(2026, 12, 9, 10, 0, tzinfo=BERLIN)
    nxt = next_occurrence(None, spec, BERLIN, after=after)
    assert nxt == dt.datetime(2026, 12, 14, 9, 0, tzinfo=BERLIN)
    # before Monday's fire time on the same day -> same day
    before = dt.datetime(2026, 12, 7, 8, 0, tzinfo=BERLIN)
    nxt2 = next_occurrence(None, spec, BERLIN, after=before)
    assert nxt2 == dt.datetime(2026, 12, 7, 9, 0, tzinfo=BERLIN)
    # just after Monday's fire -> next week
    just_after = dt.datetime(2026, 12, 7, 9, 1, tzinfo=BERLIN)
    nxt3 = next_occurrence(nxt2, spec, BERLIN, after=just_after)
    assert nxt3 == dt.datetime(2026, 12, 14, 9, 0, tzinfo=BERLIN)


# --- monthly --------------------------------------------------------------


def test_monthly_day_31_clamps_in_february():
    first = _berlin_first(2026, 1, 31, 9, 0)
    spec = _spec(first, "monthly", detail=31)
    nxt = next_occurrence(None, spec, BERLIN,
                          after=dt.datetime(2026, 2, 1, tzinfo=BERLIN))
    assert nxt == dt.datetime(2026, 2, 28, 9, 0, tzinfo=BERLIN)  # 2026 not leap


def test_monthly_day_30_clamps_in_february_leap_year():
    first = _berlin_first(2028, 1, 30, 9, 0)  # 2028 is a leap year
    spec = _spec(first, "monthly", detail=30)
    nxt = next_occurrence(None, spec, BERLIN,
                          after=dt.datetime(2028, 2, 1, tzinfo=BERLIN))
    assert nxt == dt.datetime(2028, 2, 29, 9, 0, tzinfo=BERLIN)


def test_monthly_does_not_drift_across_month_lengths():
    first = _berlin_first(2026, 1, 31, 9, 0)
    spec = _spec(first, "monthly", detail=31)
    fires = materialize_occurrences(
        spec, BERLIN, horizon=dt.datetime(2026, 6, 15, tzinfo=BERLIN),
        existing_fires=[], now=_berlin_first(2026, 1, 1, 0, 0),
    )
    assert [f.day for f in fires] == [31, 28, 31, 30, 31]
    assert [f.month for f in fires] == [1, 2, 3, 4, 5]


# --- timezone change ------------------------------------------------------


def test_timezone_change_reanchors_event():
    first_local = dt.datetime(2026, 12, 1, 9, 0, tzinfo=BERLIN)
    first_utc = first_local.astimezone(UTC)
    spec = _spec(first_utc, "daily")
    after = dt.datetime(2026, 12, 3, tzinfo=BERLIN)
    berlin_fire = next_occurrence(None, spec, BERLIN, after=after)
    ny = ZoneInfo("America/New_York")
    ny_fire = next_occurrence(None, spec, ny, after=after.astimezone(ny))
    # same local 09:00, different timezone -> different UTC instants
    assert berlin_fire.astimezone(UTC) != ny_fire.astimezone(UTC)
    assert berlin_fire.hour == 9 and ny_fire.hour == 9


# --- materialize ----------------------------------------------------------


def test_materialize_idempotent_and_respects_horizon():
    first = _berlin_first(2026, 12, 1, 9, 0)
    spec = _spec(first, "daily")
    now = _berlin_first(2026, 12, 1, 0, 0)
    horizon = now + dt.timedelta(days=60)
    fires = materialize_occurrences(spec, BERLIN, horizon, [], now=now)
    assert len(fires) == 60  # Dec 1..31 + Jan 1..29 (Jan 30 09:00 > horizon)
    assert all(now <= f <= horizon for f in fires)
    # calling again with those fires returns nothing new
    again = materialize_occurrences(spec, BERLIN, horizon, fires, now=now)
    assert again == []