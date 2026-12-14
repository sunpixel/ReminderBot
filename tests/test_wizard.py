"""Tests for the in-memory wizard state store."""

import datetime as dt

from schedulebot.wizard import WizardState, WizardStore

T0 = dt.datetime(2026, 12, 14, 12, 0, tzinfo=dt.timezone.utc)


def make_store(timeout: int = 600):
    return WizardStore(timeout_seconds=timeout, now=lambda: T0)


def test_start_get_update():
    store = make_store()
    assert store.get(1) is None
    store.start(1, "create_event", {"title": "Dentist"})
    st = store.get(1)
    assert isinstance(st, WizardState)
    assert st.user_id == 1
    assert st.kind == "create_event"
    assert st.data["title"] == "Dentist"
    assert st.step == ""
    assert st.started_at == T0

    store.update(1, step="when", when="tomorrow 18:30")
    st = store.get(1)
    assert st.step == "when"
    assert st.data["when"] == "tomorrow 18:30"
    # existing data preserved
    assert st.data["title"] == "Dentist"


def test_cancel_removes_state():
    store = make_store()
    store.start(1, "create_event", {})
    store.cancel(1)
    assert store.get(1) is None


def test_timeout_expiry_removes_stale_state():
    store = make_store(timeout=600)
    store.start(1, "create_event", {})
    # not stale yet
    assert store.expire_stale(T0 + dt.timedelta(seconds=599)) == 0
    assert store.get(1) is not None
    # now stale
    removed = store.expire_stale(T0 + dt.timedelta(seconds=601))
    assert removed == 1
    assert store.get(1) is None


def test_replacing_active_wizard():
    store = make_store()
    store.start(1, "create_event", {"a": 1})
    store.start(1, "settings_language", {"b": 2})
    st = store.get(1)
    assert st.kind == "settings_language"
    assert st.data == {"b": 2}


def test_unknown_user_returns_none():
    store = make_store()
    assert store.get(42) is None
    store.update(42, step="x")  # must not crash or create state
    assert store.get(42) is None
    store.cancel(42)  # must not crash
    store.expire_stale(T0)  # must not crash


def test_concurrent_users_independent():
    store = make_store()
    store.start(1, "create_event", {"title": "A"})
    store.start(2, "create_event", {"title": "B"})
    store.update(1, step="title")
    assert store.get(1).data == {"title": "A"}
    assert store.get(1).step == "title"
    assert store.get(2).data == {"title": "B"}
    assert store.get(2).step == ""
    store.cancel(1)
    assert store.get(1) is None
    assert store.get(2) is not None