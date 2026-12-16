"""Offline Google OAuth and calendar tests. No real accounts/network required."""

import asyncio
import datetime as dt
from dataclasses import replace
from urllib.parse import parse_qs, urlsplit

import pytest
import pytest_asyncio
from aiohttp.test_utils import TestClient, TestServer
from aiohttp import web
from cryptography.fernet import Fernet
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import create_async_engine

from schedulebot.config import Settings
from schedulebot.db import init_db, session_factory
from schedulebot.google_calendar import CalendarError, CalendarIntegration, normalize_event
from schedulebot.google_oauth import REDIRECT_URI, REVOKE_URL, SCOPES, TOKEN_URL, TokenCipher
from schedulebot.models import GoogleCalendarSelection, GoogleCredential, GoogleOAuthState, User

NOW = dt.datetime(2026, 12, 15, 12)


@pytest_asyncio.fixture
async def integration(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'google.sqlite3'}")
    await init_db(engine)
    factory = session_factory(engine)
    async with factory() as session:
        session.add_all([User(telegram_id=1, timezone="UTC"), User(telegram_id=2, timezone="UTC")])
        await session.commit()
    settings = Settings(bot_token="unused", google_client_id="client", google_client_secret="secret",
                        google_token_key=Fernet.generate_key().decode())
    connector = CalendarIntegration(settings, factory)
    yield connector
    await connector.stop()
    await engine.dispose()


def tokens(**kwargs):
    return dict(access_token="private-access", refresh_token="private-refresh", expires_in=3600,
                scope=" ".join(SCOPES), **kwargs)


async def authorize(connector, monkeypatch, uid=1):
    async def exchange(method, url, **kwargs):
        assert url == TOKEN_URL
        return tokens()
    monkeypatch.setattr(connector, "_request", exchange)
    url = await connector.connect_url(uid)
    state = parse_qs(urlsplit(url).query)["state"][0]
    assert await connector.complete_oauth(state, "private-code") == uid
    return state


async def test_disabled_optional_configuration_and_invalid_key(integration):
    disabled = CalendarIntegration(Settings(bot_token="unused"), integration.sessions)
    await disabled.start()
    await disabled.stop()
    assert not disabled.enabled
    with pytest.raises(CalendarError, match="not configured"):
        await disabled.connect_url(1)
    with pytest.raises(CalendarError, match="key"):
        TokenCipher("not-a-key")
    with pytest.raises(CalendarError, match="setup"):
        await integration.connect_url(999)


async def test_oauth_scope_state_encrypted_persistence_and_user_binding(integration, monkeypatch, caplog):
    url = await integration.connect_url(2)
    query = parse_qs(urlsplit(url).query)
    assert query["redirect_uri"] == [REDIRECT_URI]
    assert set(query["scope"][0].split()) == set(SCOPES)
    assert query["access_type"] == ["offline"]
    assert query["prompt"] == ["consent"]
    assert len(query["state"][0]) >= 40
    state = query["state"][0]
    async with integration.sessions() as session:
        row = await session.scalar(select(GoogleOAuthState))
        assert row.user_id == 2
        assert row.state_hash != state
        assert row.expires_at > dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)
    async def exchange(method, url, **kwargs):
        assert kwargs["data"]["code"] == "private-code"
        return tokens()
    monkeypatch.setattr(integration, "_request", exchange)
    assert await integration.complete_oauth(state, "private-code") == 2
    async with integration.sessions() as session:
        row = await session.get(GoogleCredential, 2)
        assert row.access_token != "private-access" and row.refresh_token != "private-refresh"
        cipher = TokenCipher(integration.settings.google_token_key)
        assert cipher.decrypt(row.access_token) == "private-access"
        assert cipher.decrypt(row.refresh_token) == "private-refresh"
        assert await session.get(GoogleCredential, 1) is None
    assert "private-access" not in caplog.text and "private-refresh" not in caplog.text
    with pytest.raises(CalendarError, match="already used"):
        await integration.complete_oauth(state, "private-code")


async def test_atomic_concurrent_replay_across_instances(integration, monkeypatch):
    other = CalendarIntegration(integration.settings, integration.sessions)
    calls = []
    async def exchange(method, url, **kwargs):
        calls.append(1)
        await asyncio.sleep(0)
        return tokens()
    monkeypatch.setattr(integration, "_request", exchange)
    monkeypatch.setattr(other, "_request", exchange)
    state = parse_qs(urlsplit(await integration.connect_url(1)).query)["state"][0]
    results = await asyncio.gather(integration.complete_oauth(state, "code"),
                                   other.complete_oauth(state, "code"), return_exceptions=True)
    assert sum(result == 1 for result in results) == 1
    assert sum(isinstance(result, CalendarError) for result in results) == 1
    assert len(calls) == 1
    await other.stop()


async def test_state_expiry_replaced_links_denial_and_scope_rejection(integration, monkeypatch):
    first = parse_qs(urlsplit(await integration.connect_url(1)).query)["state"][0]
    second = parse_qs(urlsplit(await integration.connect_url(1)).query)["state"][0]
    with pytest.raises(CalendarError):
        await integration.complete_oauth(first, "code")
    async with integration.sessions() as session:
        await session.execute(update(GoogleOAuthState).values(expires_at=NOW - dt.timedelta(days=500)))
        await session.commit()
    with pytest.raises(CalendarError):
        await integration.complete_oauth(second, "code")
    third = parse_qs(urlsplit(await integration.connect_url(1)).query)["state"][0]
    with pytest.raises(CalendarError, match="not completed"):
        await integration.complete_oauth(third, None, denied=True)
    with pytest.raises(CalendarError, match="already used"):
        await integration.complete_oauth(third, "code")
    async def partial(method, url, **kwargs):
        data = tokens()
        data["scope"] = SCOPES[0]
        return data
    monkeypatch.setattr(integration, "_request", partial)
    fourth = parse_qs(urlsplit(await integration.connect_url(1)).query)["state"][0]
    with pytest.raises(CalendarError, match="Both read-only"):
        await integration.complete_oauth(fourth, "code")
    async with integration.sessions() as session:
        assert (await session.get(GoogleCredential, 1)).refresh_token is None


async def test_refresh_and_restart_keep_encrypted_refresh_when_response_omits_it(integration, monkeypatch):
    await authorize(integration, monkeypatch)
    async with integration.sessions() as session:
        await session.execute(update(GoogleCredential).values(expires_at=NOW))
        await session.commit()
    calls = []
    async def api(method, url, **kwargs):
        calls.append(url)
        if url == TOKEN_URL:
            assert kwargs["data"]["refresh_token"] == "private-refresh"
            assert kwargs["data"]["grant_type"] == "refresh_token"
            return {"access_token": "new-private-access", "expires_in": 3600}
        assert kwargs["headers"]["Authorization"] == "Bearer new-private-access"
        return {"items": [{"id": "a", "summary": "Work", "timeZone": "Europe/Berlin"}]}
    monkeypatch.setattr(integration, "_request", api)
    listed = await integration.calendars(1)
    assert listed[0].id == "a" and not listed[0].selected
    async with integration.sessions() as session:
        credential = await session.get(GoogleCredential, 1)
        cipher = TokenCipher(integration.settings.google_token_key)
        assert cipher.decrypt(credential.refresh_token) == "private-refresh"
        assert cipher.decrypt(credential.access_token) == "new-private-access"
    # A fresh process-equivalent object needs no in-memory OAuth session.
    restarted = CalendarIntegration(integration.settings, integration.sessions)
    monkeypatch.setattr(restarted, "_request", api)
    await restarted.calendars(1)
    assert calls.count(TOKEN_URL) == 1
    await restarted.stop()


async def test_calendar_pagination_selection_isolation_snapshot_and_cancellations(integration, monkeypatch):
    await authorize(integration, monkeypatch)
    await authorize(integration, monkeypatch, uid=2)
    event_calls = []
    async def api(method, url, **kwargs):
        params = kwargs["params"]
        if url.endswith("/calendarList"):
            if "pageToken" not in params:
                return {"items": [], "nextPageToken": "cal-page-2"}
            return {"items": [{"id": "work@example.com", "summary": "Work", "timeZone": "Europe/Berlin"}]}
        assert "work%40example.com/events" in url
        assert params["singleEvents"] == "true" and params["showDeleted"] == "true"
        assert params["timeMin"] == "2026-12-14T12:00:00Z"
        assert params["timeMax"] == "2027-03-15T12:00:00Z"
        event_calls.append(dict(params))
        if "pageToken" not in params:
            return {"items": [{"id": "repeat_20261216T090000Z", "summary": "Team",
                                "start": {"dateTime": "2026-12-16T10:00:00+01:00"},
                                "end": {"dateTime": "2026-12-16T11:00:00+01:00"}}],
                    "nextPageToken": "event-page-2"}
        return {"items": [{"id": "removed", "status": "cancelled"},
                            {"id": "holiday", "start": {"date": "2026-12-17"},
                             "end": {"date": "2026-12-18"}}]}
    monkeypatch.setattr(integration, "_request", api)
    with pytest.raises(CalendarError, match="not available"):
        await integration.select_calendar(1, "unowned")
    await integration.select_calendar(1, "work@example.com")
    assert (await integration.calendars(1))[0].selected
    assert not (await integration.calendars(2))[0].selected
    snapshot = await integration.snapshot(1, now=NOW)
    assert snapshot.selected_calendar_ids == ("work@example.com",)
    assert len(snapshot.events) == 3 and len(event_calls) == 2
    assert snapshot.events[0].start_utc == dt.datetime(2026, 12, 16, 9)
    assert snapshot.events[1].cancelled and snapshot.events[1].start_utc is None
    assert snapshot.events[2].all_day and snapshot.events[2].start_utc == dt.datetime(2026, 12, 17, 8)
    assert (await integration.snapshot(2, now=NOW)).events == []
    await integration.select_calendar(1, "work@example.com", False)
    assert (await integration.snapshot(1, now=NOW)).selected_calendar_ids == ()


def test_normalization_stable_move_distinct_calendars_dst_all_day_and_details():
    data = {"id": "instance", "summary": "Title", "description": "Details", "location": "Office",
            "start": {"dateTime": "2026-06-01T12:00:00+02:00"},
            "end": {"dateTime": "2026-06-01T13:00:00+02:00"}}
    first = normalize_event("a", "Europe/Berlin", data)
    assert first.detail == "Details\nOffice" and first.start_utc == dt.datetime(2026, 6, 1, 10)
    data["start"] = {"dateTime": "2026-06-02T12:00:00+02:00"}
    moved = normalize_event("a", "Europe/Berlin", data)
    assert first.external_uid == moved.external_uid
    assert first.external_uid != normalize_event("b", "Europe/Berlin", data).external_uid
    cancelled = normalize_event("a", "Europe/Berlin", {"id": "instance", "status": "cancelled"})
    assert first.external_uid == cancelled.external_uid
    all_day = normalize_event("a", "Europe/Berlin", {"id": "day", "start": {"date": "2026-06-01"},
                                                      "end": {"date": "2026-06-03"}})
    assert all_day.start_utc == dt.datetime(2026, 6, 1, 7)
    assert all_day.end_utc == dt.datetime(2026, 6, 2, 22)
    for broken in ({"start": {}, "end": {}}, {"id": "x", "start": {}, "end": {}}):
        with pytest.raises(CalendarError):
            normalize_event("a", "UTC", broken)
    with pytest.raises(CalendarError, match="timezone"):
        normalize_event("a", "invalid/zone", data)


async def test_partial_page_failure_never_returns_authoritative_snapshot(integration, monkeypatch):
    await authorize(integration, monkeypatch)
    async with integration.sessions() as session:
        session.add(GoogleCalendarSelection(user_id=1, calendar_id="a", timezone="UTC"))
        await session.commit()
    async def api(method, url, **kwargs):
        if "pageToken" not in kwargs["params"]:
            return {"items": [], "nextPageToken": "next"}
        raise CalendarError("Google access denied; check permissions or reconnect.")
    monkeypatch.setattr(integration, "_request", api)
    with pytest.raises(CalendarError, match="denied"):
        await integration.fetch_changes(1, now=NOW)


async def test_disconnect_deletes_credentials_and_states_even_on_revoke_failure(integration, monkeypatch):
    state = await authorize(integration, monkeypatch)
    pending = parse_qs(urlsplit(await integration.connect_url(1)).query)["state"][0]
    async with integration.sessions() as session:
        session.add(GoogleCalendarSelection(user_id=1, calendar_id="a", timezone="UTC"))
        await session.commit()
    async def unavailable(method, url, **kwargs):
        assert url == REVOKE_URL and kwargs["data"]["token"] == "private-refresh"
        raise CalendarError("Google is unavailable")
    monkeypatch.setattr(integration, "_request", unavailable)
    with pytest.raises(CalendarError, match="Local Google credentials deleted"):
        await integration.disconnect(1)
    async with integration.sessions() as session:
        assert await session.get(GoogleCredential, 1) is None
        assert await session.scalar(select(func.count()).select_from(GoogleOAuthState)) == 0
        assert await session.scalar(select(func.count()).select_from(GoogleCalendarSelection)) == 0
        assert await session.get(User, 1) is not None
    with pytest.raises(CalendarError):
        await integration.complete_oauth(pending, "code")


async def test_wrong_encryption_key_is_safe_and_disconnect_still_deletes(integration, monkeypatch):
    await authorize(integration, monkeypatch)
    integration.settings = replace(integration.settings, google_token_key=Fernet.generate_key().decode())
    integration._cipher = None
    with pytest.raises(CalendarError, match="cannot be decrypted"):
        await integration.calendars(1)
    with pytest.raises(CalendarError, match="Local Google credentials deleted"):
        await integration.disconnect(1)
    async with integration.sessions() as session:
        assert await session.get(GoogleCredential, 1) is None


async def test_callback_checks_host_duplicate_state_and_denial_no_payload_logging(integration, monkeypatch, caplog):
    await authorize(integration, monkeypatch)
    app = web.Application()
    app.router.add_get("/oauth/google/callback", integration._callback)
    async with TestClient(TestServer(app)) as client:
        response = await client.get("/oauth/google/callback?state=bad&code=private-code",
                                    headers={"Host": "attacker.example"})
        assert response.status == 400
        response = await client.get("/oauth/google/callback?state=x&state=y&code=private-code",
                                    headers={"Host": "localhost:8080"})
        assert response.status == 400
        state = parse_qs(urlsplit(await integration.connect_url(1)).query)["state"][0]
        response = await client.get("/oauth/google/callback", params={"state": state, "error": "access_denied"},
                                    headers={"Host": "localhost:8080"})
        assert response.status == 400 and "not completed" in await response.text()
        assert response.headers["Cache-Control"] == "no-store"
        assert response.headers["Referrer-Policy"] == "no-referrer"
    assert "private-code" not in caplog.text


async def test_real_http_wrapper_never_echoes_error_bodies_or_tokens(integration, caplog):
    async def denied(request):
        assert request.headers["Authorization"] == "Bearer hidden-token"
        return web.json_response({"error": "private-token-server-body"}, status=403)
    app = web.Application()
    app.router.add_get("/denied", denied)
    async with TestServer(app) as server:
        with pytest.raises(CalendarError, match="access denied") as error:
            await integration._request("GET", str(server.make_url("/denied")),
                                       headers={"Authorization": "Bearer hidden-token"})
    assert "private-token-server-body" not in str(error.value)
    assert "hidden-token" not in str(error.value)
    assert "private-token-server-body" not in caplog.text
    assert "hidden-token" not in caplog.text


async def test_disconnect_during_inflight_callback_cannot_recreate_credentials(integration, monkeypatch):
    state = parse_qs(urlsplit(await integration.connect_url(1)).query)["state"][0]
    entered, release = asyncio.Event(), asyncio.Event()
    async def exchange(method, url, **kwargs):
        entered.set()
        await release.wait()
        return tokens()
    monkeypatch.setattr(integration, "_request", exchange)
    callback = asyncio.create_task(integration.complete_oauth(state, "code"))
    await entered.wait()
    # Separate instance intentionally does not share the in-memory locks.
    other = CalendarIntegration(integration.settings, integration.sessions)
    await other.disconnect(1)
    release.set()
    with pytest.raises(CalendarError, match="disconnected"):
        await callback
    async with integration.sessions() as session:
        assert await session.get(GoogleCredential, 1) is None
    await other.stop()


async def test_selection_persists_after_restart_and_current_calendar_timezone_wins(integration, monkeypatch):
    await authorize(integration, monkeypatch)
    async with integration.sessions() as session:
        session.add(GoogleCalendarSelection(user_id=1, calendar_id="a", timezone="UTC"))
        await session.commit()
    restarted = CalendarIntegration(integration.settings, integration.sessions)
    async def api(method, url, **kwargs):
        return {"timeZone": "Asia/Tokyo", "items": [{"id": "all-day",
                "start": {"date": "2026-12-16"}, "end": {"date": "2026-12-17"}}]}
    monkeypatch.setattr(restarted, "_request", api)
    snapshot = await restarted.snapshot(1, now=NOW)
    assert snapshot.selected_calendar_ids == ("a",)
    assert snapshot.events[0].timezone == "Asia/Tokyo"
    assert snapshot.events[0].start_utc == dt.datetime(2026, 12, 16)
    await restarted.stop()


async def test_start_stop_listener_is_loopback_only_and_disables_access_logs(integration, monkeypatch):
    calls = []
    class FakeRunner:
        def __init__(self, app, **kwargs):
            calls.append(kwargs)
        async def setup(self):
            calls.append("setup")
        async def cleanup(self):
            calls.append("cleanup")
    class FakeSite:
        def __init__(self, runner, host, port):
            calls.append((host, port))
        async def start(self):
            calls.append("start")
    monkeypatch.setattr(web, "AppRunner", FakeRunner)
    monkeypatch.setattr(web, "TCPSite", FakeSite)
    await integration.start()
    await integration.start()
    await integration.stop()
    assert calls == [{"access_log": None}, "setup", ("127.0.0.1", 8080), "start", "cleanup"]
