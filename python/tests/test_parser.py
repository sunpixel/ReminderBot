"""Task 6 tests: rule-based NL parser for EN/RU/ES."""

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from schedulebot.parser import ParseResult, parse_event_input

TZ = ZoneInfo("Europe/Berlin")
# Monday 2026-12-14, 10:00 UTC = 11:00 Berlin local (CET).
NOW = datetime(2026, 12, 14, 10, 0, tzinfo=ZoneInfo("UTC"))
LOCAL = datetime(2026, 12, 14, 11, 0)  # naive local now

FRIDAY = datetime(2026, 12, 18, 14, 30)  # next Friday from Monday


def parse(text, lang="en", now=NOW, tz=TZ):
    return parse_event_input(text, lang, now, tz)


class TestBasicsThreeLanguages:
    def test_english(self):
        r = parse("dentist friday 14:30")
        assert isinstance(r, ParseResult)
        assert r.ok
        assert r.title == "dentist"
        assert r.fire_local == FRIDAY
        assert r.missing == []
        assert r.raw == "dentist friday 14:30"

    def test_russian(self):
        r = parse("к врачу пятница 14:30", lang="ru")
        assert r.ok
        assert r.title == "к врачу"
        assert r.fire_local == FRIDAY
        assert r.missing == []

    def test_spanish(self):
        r = parse("dentista viernes 14:30", lang="es")
        assert r.ok
        assert r.title == "dentista"
        assert r.fire_local == FRIDAY
        assert r.missing == []


class TestTimeOnly:
    def test_future_time_today(self):
        r = parse("call mom 14:30")
        assert r.ok
        assert r.title == "call mom"
        assert r.fire_local == datetime(2026, 12, 14, 14, 30)
        assert r.missing == ["date"]

    def test_past_time_rolls_to_tomorrow(self):
        r = parse("call mom 09:00")
        assert r.ok
        assert r.fire_local == datetime(2026, 12, 15, 9, 0)
        assert r.missing == ["date"]


class TestDateOnly:
    def test_weekday_without_time(self):
        r = parse("dentist friday")
        assert not r.ok
        assert r.fire_local is None
        assert r.title == "dentist"
        assert "time" in r.missing

    def test_today_without_time_ru(self):
        r = parse("магазин сегодня", lang="ru")
        assert not r.ok
        assert r.fire_local is None
        assert "time" in r.missing


class TestPastAndGarbage:
    def test_explicit_past_is_not_ok(self):
        # "today" + a time already behind us: detected, not silently moved.
        r = parse("dentist today 09:00")
        assert r.fire_local == datetime(2026, 12, 14, 9, 0)
        assert not r.ok

    def test_punctuation_only_is_all_missing(self):
        r = parse("??? !!!")
        assert not r.ok
        assert r.title is None
        assert r.fire_local is None
        assert set(r.missing) == {"title", "date", "time"}

    def test_empty_input(self):
        r = parse("")
        assert not r.ok
        assert r.title is None
        assert r.fire_local is None
        assert set(r.missing) == {"title", "date", "time"}

    def test_title_only_all_date_time_missing(self):
        r = parse("buy milk")
        assert not r.ok
        assert r.title == "buy milk"
        assert r.fire_local is None
        assert set(r.missing) == {"date", "time"}


class TestRelativeAndExtras:
    def test_in_30_minutes_en(self):
        r = parse("in 30 minutes take pills")
        assert r.ok
        assert r.fire_local == LOCAL + timedelta(minutes=30)
        assert r.title == "take pills"

    def test_cherez_15_minut_ru(self):
        r = parse("через 15 минут перезвонить", lang="ru")
        assert r.ok
        assert r.fire_local == LOCAL + timedelta(minutes=15)
        assert r.title == "перезвонить"

    def test_en_30_minutos_es(self):
        r = parse("en 30 minutos llamar a juan", lang="es")
        assert r.ok
        assert r.fire_local == LOCAL + timedelta(minutes=30)
        assert r.title == "llamar a juan"

    def test_russian_hour_short_form(self):
        r = parse("врач 14 ч", lang="ru")
        assert r.ok
        assert r.fire_local == datetime(2026, 12, 14, 14, 0)

    def test_single_digit_hour(self):
        r = parse("dentist 9:05 tomorrow")
        assert r.ok
        assert r.fire_local == datetime(2026, 12, 15, 9, 5)

    def test_tomorrow_en(self):
        r = parse("dentist tomorrow 10:00")
        assert r.ok
        assert r.fire_local == datetime(2026, 12, 15, 10, 0)

    def test_today_ru(self):
        r = parse("магазин сегодня 13:00", lang="ru")
        assert r.ok
        assert r.fire_local == datetime(2026, 12, 14, 13, 0)

    def test_tonight_en(self):
        r = parse("movie tonight 20:00")
        assert r.ok
        assert r.fire_local == datetime(2026, 12, 14, 20, 0)

    def test_next_week_en(self):
        r = parse("call mom next week 10:00")
        assert r.ok
        assert r.fire_local == datetime(2026, 12, 21, 10, 0)

    def test_next_week_ru(self):
        r = parse("позвонить маме на следующей неделе 10:00", lang="ru")
        assert r.ok
        assert r.fire_local == datetime(2026, 12, 21, 10, 0)
        assert r.title == "позвонить маме"

    def test_weekday_same_day_future_time_stays_today(self):
        # Monday 11:00 local; "monday 14:00" -> today (still future).
        r = parse("standup monday 14:00")
        assert r.ok
        assert r.fire_local == datetime(2026, 12, 14, 14, 0)

    def test_weekday_same_day_past_time_rolls_week(self):
        r = parse("standup monday 09:00")
        assert r.ok
        assert r.fire_local == datetime(2026, 12, 21, 9, 0)

    def test_invalid_hour_ignored(self):
        r = parse("dentist 25:00")
        assert not r.ok
        assert r.fire_local is None
        assert "time" in r.missing

    def test_deterministic_and_raw_preserved(self):
        r = parse("  Dentist   friday  14:30  ")
        assert r.raw == "  Dentist   friday  14:30  "
        assert r.title == "Dentist"


class TestExplicitDates:
    def test_iso_date_and_glue(self):
        r = parse("Dentist on 2026-12-25 at 15:00")
        assert r.fire_local == datetime(2026, 12, 25, 15, 0)
        assert r.title == "Dentist"

    def test_dot_date(self):
        r = parse("Dentist 25.12.2026 15:00")
        assert r.fire_local == datetime(2026, 12, 25, 15, 0)
        assert r.title == "Dentist"

    def test_invalid_date_does_not_become_tomorrow(self):
        r = parse("Dentist 2026-02-31 15:00")
        assert not r.ok
        assert r.fire_local is None

    def test_past_explicit_date_is_not_shifted(self):
        r = parse("Dentist 2025-12-25 15:00")
        assert not r.ok
        assert r.fire_local == datetime(2025, 12, 25, 15, 0)
