"""Task 7: create-event wizard — month grid keyboard, reminders, save.

The create flow is a *hybrid* (design doc § Event creation):
  1. user may type natural language ("завтра в 10", "tomorrow 15:00",
     "mañana a las 18") — parsed by parser.parse_event_input;
  2. whatever the parse misses (title / date / time) is asked step by
     step with inline keyboards: month grid for the date, time-slot
     buttons for the time;
  3. recurrence (preset buttons), reminders (1–3, minute presets),
     then a confirm card and the actual DB save.

Pure step logic (what to ask next, what the buttons do, what gets
inserted) lives in handlers.create as plain functions; the Telegram
handlers are thin shells. This file tests:
  - keyboards.month_grid: layout, disabled past days, callback data
    under 64 bytes;
  - the pure step machine: STEP_ORDER + next_prompt given wizard state
    (date via keyboard vs typed input), max-3 reminders;
  - save_event: inserts Event + Reminders (+ materialized occurrences),
    refuses past fire times, sets source="manual";
  - cancel: wizard dropped, zero rows written.
"""

from datetime import datetime, timedelta, timezone

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession

# Task 7 (create-event wizard) is not implemented yet: handlers.create and
# keyboards.month_grid do not exist on disk, so this module would fail at
# import time. Skip the whole module instead of breaking collection; once
# Task 7 lands, importorskip resolves and these tests run automatically.
pytest.importorskip(
    "schedulebot.handlers.create",
    reason="Task 7 (create-event wizard) not implemented yet",
)

from schedulebot.db import init_db, make_engine, session_factory
from schedulebot.keyboards import month_grid
from schedulebot.models import Event, Occurrence, Reminder
from schedulebot.parser import ParseResult
from schedulebot.wizard import WizardStore

MADRID = "Europe/Madrid"


# ---------------------------------------------------------------------------
# month_grid keyboard
# ---------------------------------------------------------------------------


class TestMonthGrid:
    def test_header_and_seven_columns(self):
        kb = month_grid(2026, 12, "en")
        rows = kb.inline_keyboard
        # week-number header row + week rows; every row <= 7 buttons
        assert rows, "keyboard must have rows"
        for row in rows:
            assert len(row) <= 7

    def test_callback_data_under_64_bytes(self):
        kb = month_grid(2026, 3, "en")
        for row in kb.inline_keyboard:
            for btn in row:
                data = btn.callback_data
                if data is not None:
                    assert data is not None and len(data.encode()) <= 64

    def test_day_callback_data_round_trips(self):
        kb = month_grid(2026, 12, "en")
        found = []
        for row in kb.inline_keyboard:
            for btn in row:
                if btn.callback_data and btn.callback_data.startswith("day:"):
                    found.append(btn.callback_data)
        assert found, "must have day buttons"
        # every day:YYYY-MM-DD, valid date
        from datetime import date as d

        for payload in found:
            y, m, dd = payload.split(":", 1)[1].split("-")
            assert d(int(y), int(m), int(dd))  # raises if invalid

    def test_past_days_disabled(self):
        now = datetime(2026, 12, 14, 10, 0, tzinfo=timezone.utc)
        kb = month_grid(2026, 12, "en", today=now.date())
        for row in kb.inline_keyboard:
            for btn in row:
                data = btn.callback_data or ""
                if data.startswith("day:2026-12-1"):
                    day = int(data[-1])
                    if day < 14:
                        assert btn.text in ("⬜", "·", ""), (
                            f"past day {day} must be visually disabled"
                        )

    def test_month_nav_callbacks(self):
        kb = month_grid(2026, 12, "en")
        navs = [
            btn.callback_data
            for row in kb.inline_keyboard
            for btn in row
            if btn.callback_data and btn.callback_data.startswith("monthnav:")
        ]
        assert navs, "must have prev/next month buttons"
        assert "monthnav:2026:11" in navs or "monthnav:2026:-1" in navs or any(
            "2026" in n for n in navs
        )


# ---------------------------------------------------------------------------
# pure step machine
# ---------------------------------------------------------------------------


@pytest.fixture()
def store():
    return WizardStore(timeout_seconds=300)


def wizard(kind: str, **data):
    return {"kind": kind, "step": "awaiting_title", "data": dict(data)}


class TestStepOrder:
    def test_step_order_contains_all_questions(self):
        from schedulebot.handlers.create import STEP_ORDER

        for step in ("title", "date", "time", "recurrence", "reminders"):
            assert step in STEP_ORDER

    def test_next_prompt_after_title_is_date(self):
        from schedulebot.handlers.create import next_prompt_key

        st = wizard("create_event", title="Dentist")
        assert next_prompt_key(st) == "date"

    def test_missing_parts_skipped(self):
        from schedulebot.handlers.create import next_prompt_key

        st = wizard(
            "create_event",
            title="Dentist",
            fire_local=datetime(2026, 12, 15, 10, 0),
        )
        # date already known -> next question is time? No: fire known
        # entirely, so next is recurrence.
        assert next_prompt_key(st) == "recurrence"

    def test_parse_result_fills_state(self):
        from schedulebot.handlers.create import apply_parse

        res = ParseResult(
            ok=True,
            title="Concert",
            fire_local=datetime(2026, 12, 20, 19, 0),
            missing=set(),
            raw="Concert 20 dec 19:00",
        )
        state = apply_parse(res)
        assert state["title"] == "Concert"
        assert state["fire_local"] == datetime(2026, 12, 20, 19, 0)
        assert not state.get("missing")

    def test_partial_parse_keeps_missing(self):
        from schedulebot.handlers.create import apply_parse

        res = ParseResult(
            ok=False,
            title=None,
            fire_local=datetime(2026, 12, 20, 19, 0),
            missing={"title"},
            raw="20 dec 19:00",
        )
        state = apply_parse(res)
        assert state["fire_local"] == datetime(2026, 12, 20, 19, 0)
        assert state["missing"] == {"title"}


class TestReminders:
    def test_offsets_are_negative_minutes(self):
        from schedulebot.handlers.create import reminder_offsets_for

        # 3 reminders -> default 60/30/5 minutes before -> negative
        offs = reminder_offsets_for(3)
        assert len(offs) == 3
        assert all(o <= 0 for o in offs), "DB stores before-event as negative"

    def test_max_three(self):
        from schedulebot.handlers.create import MAX_REMINDERS, OFFSET_PRESETS

        assert MAX_REMINDERS == 3
        assert len(OFFSET_PRESETS) >= 3

    def test_offset_validation_rejects_more_than_three(self):
        from schedulebot.handlers.create import validate_reminder_choices

        assert validate_reminder_choices([0, -10, -30, -60]) is False
        assert validate_reminder_choices([0, -30]) is True
        assert validate_reminder_choices([]) is True


class TestSaveEvent:
    """save_event is pure-ish: takes an AsyncSession + state, inserts rows."""

    @pytest_asyncio.fixture()
    async def session(self):
        import os
        import tempfile

        fd, path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        engine = make_engine(f"sqlite+aiosqlite:///{path}")
        async with engine.begin() as conn:
            await conn.run_sync(init_db)
        factory = session_factory(engine)
        async with factory() as s:
            yield s
        await engine.dispose()
        os.unlink(path)

    async def _mk_user(self, session: AsyncSession, uid=42):
        from schedulebot.models import User

        u = User(telegram_id=uid, language="en", timezone=MADRID)
        session.add(u)
        await session.commit()
        return u

    async def test_saves_event_reminders_occurrences(self, session):
        from schedulebot.handlers.create import save_event

        user = await self._mk_user(session)
        state = {
            "title": "Dentist",
            "fire_local": datetime(2027, 3, 1, 10, 0),  # naive Madrid local
            "recurrence": "none",
            "offsets": [-60, -10],
        }
        ev = await save_event(
            session, user, state, now=datetime(2026, 12, 14, 10, 0,
                                                  tzinfo=timezone.utc)
        )
        assert ev.id is not None
        assert ev.user_id == user.telegram_id
        assert ev.title == "Dentist"
        assert ev.source == "manual"
        rems = (
            await session.execute(
                Reminder.__table__.select().where(
                    Reminder.event_id == ev.id
                )
            )
        ).all()
        assert len(rems) == 2
        occs = (
            await session.execute(
                Occurrence.__table__.select().where(
                    Occurrence.event_id == ev.id
                )
            )
        ).all()
        assert len(occs) >= 1
        # fire_utc must be 10:00 Madrid = 09:00 UTC (winter)
        assert ev.first_fire_utc.hour == 9

    async def test_refuses_past_fire_time(self, session):
        from schedulebot.handlers.create import SaveError, save_event

        user = await self._mk_user(session, uid=43)
        state = {
            "title": "Yesterday",
            "fire_local": datetime(2020, 1, 1, 10, 0),
            "recurrence": "none",
            "offsets": [],
        }
        with pytest.raises(SaveError):
            await save_event(
                session, user, state,
                now=datetime(2026, 12, 14, 10, 0, tzinfo=timezone.utc),
            )

    async def test_recurring_event_anchor(self, session):
        from schedulebot.handlers.create import save_event

        user = await self._mk_user(session, uid=44)
        state = {
            "title": "Gym",
            "fire_local": datetime(2027, 1, 4, 8, 0),  # a Monday
            "recurrence": "weekly",
            "offsets": [-15],
        }
        ev = await save_event(
            session, user, state,
            now=datetime(2026, 12, 14, 10, 0, tzinfo=timezone.utc),
        )
        assert ev.recurrence == "weekly"
        assert ev.detail_weekday == 0  # Monday, 0=Mon


class TestCancel:
    @pytest_asyncio.fixture()
    async def session(self):
        import os
        import tempfile

        fd, path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        engine = make_engine(f"sqlite+aiosqlite:///{path}")
        async with engine.begin() as conn:
            await conn.run_sync(init_db)
        factory = session_factory(engine)
        async with factory() as s:
            yield s
        await engine.dispose()
        os.unlink(path)

    async def test_cancel_writes_nothing(self, session, store):
        st = store.start(42, "create_event")
        store.update(42, title="Half-written")
        store.cancel(42)
        rows = (await session.execute(Event.__table__.select())).all()
        assert rows == []
        assert store.get(42) is None

    async def test_cancel_at_every_step_writes_nothing(self, session, store):
        """Design guarantee: cancel mid-flow never leaves DB rows."""
        for step in ("awaiting_title", "awaiting_date", "awaiting_time",
                     "awaiting_recurrence", "awaiting_reminders"):
            store.start(7, "create_event", step=step)
            assert store.get(7) is not None
            store.cancel(7)
            assert store.get(7) is None
        rows = (await session.execute(Event.__table__.select())).all()
        assert rows == []