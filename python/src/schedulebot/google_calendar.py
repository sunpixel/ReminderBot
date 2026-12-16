"""Local-only, read-only Google Calendar connector using Google's REST API.

Snapshots are complete only on success: callers must never reconcile deletions
from a failed/partial fetch. Datetimes in DTOs are naive UTC, matching the service.
"""

import asyncio
import datetime as dt
import hashlib
from dataclasses import dataclass
from urllib.parse import quote
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import aiohttp
from aiohttp import web
from sqlalchemy import delete, select, update

from .config import Settings
from .google_oauth import (
    CalendarError, REDIRECT_URI, REVOKE_URL, SCOPES, STATE_LIFETIME, TOKEN_URL,
    TokenCipher, authorization_url, new_state, state_digest,
)
from .models import GoogleCalendarSelection, GoogleCredential, GoogleOAuthState, User

API_URL = "https://www.googleapis.com/calendar/v3"


def _now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)


def _utc(value: dt.datetime) -> dt.datetime:
    if value.tzinfo is None:
        return value
    return value.astimezone(dt.timezone.utc).replace(tzinfo=None)


@dataclass(frozen=True)
class CalendarInfo:
    id: str
    summary: str
    timezone: str
    selected: bool


@dataclass(frozen=True)
class GoogleEvent:
    external_uid: str
    calendar_id: str
    google_event_id: str
    title: str
    detail: str
    start_utc: dt.datetime | None
    end_utc: dt.datetime | None
    timezone: str
    all_day: bool
    cancelled: bool


@dataclass(frozen=True)
class CalendarSnapshot:
    events: list[GoogleEvent]
    selected_calendar_ids: tuple[str, ...]
    window_start: dt.datetime
    window_end: dt.datetime


class CalendarIntegration:
    def __init__(self, settings: Settings, sessions):
        self.settings = settings
        self.sessions = sessions
        self._cipher = None
        self._client = None
        self._runner = None
        self._locks: dict[int, asyncio.Lock] = {}

    @property
    def enabled(self) -> bool:
        return self.settings.google_enabled

    def _check_enabled(self):
        if not self.enabled:
            raise CalendarError("Google Calendar is not configured on this computer.")
        if self._cipher is None:
            self._cipher = TokenCipher(self.settings.google_token_key)
        return self._cipher

    def _lock(self, uid: int) -> asyncio.Lock:
        return self._locks.setdefault(uid, asyncio.Lock())

    async def start(self) -> None:
        """Bind IPv4 loopback only. Disabled configuration is a no-op."""
        if not self.enabled or self._runner is not None:
            return
        self._check_enabled()
        app = web.Application(client_max_size=8192)
        app.router.add_get("/oauth/google/callback", self._callback)
        runner = web.AppRunner(app, access_log=None)
        try:
            await runner.setup()
            await web.TCPSite(runner, "127.0.0.1", 8080).start()
        except OSError:
            await runner.cleanup()
            raise CalendarError("Cannot open Google callback on localhost:8080; check the port.") from None
        self._runner = runner

    async def stop(self) -> None:
        if self._runner is not None:
            await self._runner.cleanup()
            self._runner = None
        if self._client is not None:
            await self._client.close()
            self._client = None

    async def _request(self, method: str, url: str, **kwargs) -> dict:
        if self._client is None:
            self._client = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30))
        try:
            # Never put tokens in URLs. Do not follow a redirect to another host.
            async with self._client.request(method, url, allow_redirects=False, **kwargs) as response:
                if response.status >= 300:
                    if response.status in (401, 403):
                        raise CalendarError("Google access denied; check permissions or reconnect.")
                    raise CalendarError("Google request failed; retry or reconnect the account.")
                if url == REVOKE_URL:
                    return {}
                data = await response.json()
                if not isinstance(data, dict):
                    raise CalendarError("Google returned an invalid response.")
                return data
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError):
            raise CalendarError("Google is unavailable; retry later.") from None

    async def connect_url(self, uid: int) -> str:
        self._check_enabled()
        async with self._lock(uid), self.sessions() as session:
            if await session.get(User, uid) is None:
                raise CalendarError("Complete bot setup before connecting Google.")
            state, generation = new_state(), new_state()
            await session.execute(delete(GoogleOAuthState).where(
                (GoogleOAuthState.user_id == uid) | (GoogleOAuthState.expires_at <= _now())
            ))
            credential = await session.get(GoogleCredential, uid)
            if credential is None:
                session.add(GoogleCredential(user_id=uid, generation=generation))
            else:
                credential.generation = generation
            session.add(GoogleOAuthState(
                state_hash=state_digest(state), user_id=uid, generation=generation,
                expires_at=_now() + STATE_LIFETIME,
            ))
            await session.commit()
        return authorization_url(self.settings.google_client_id, state)

    async def complete_oauth(self, state: str, code: str | None, *, denied: bool = False) -> int:
        """Atomically consume state before exchange; simultaneous replay cannot win."""
        cipher = self._check_enabled()
        if not state or len(state) > 512:
            raise CalendarError("Google connection link is invalid or expired; reconnect.")
        async with self.sessions() as session:
            result = (await session.execute(delete(GoogleOAuthState).where(
                GoogleOAuthState.state_hash == state_digest(state),
                GoogleOAuthState.expires_at > _now(),
            ).returning(GoogleOAuthState.user_id, GoogleOAuthState.generation))).first()
            await session.commit()
        if result is None:
            raise CalendarError("Google connection link is invalid, expired or already used.")
        uid, generation = result
        if denied or not code:
            raise CalendarError("Google authorization was not completed. Reconnect to try again.")
        async with self._lock(uid):
            tokens = await self._request("POST", TOKEN_URL, data={
                "client_id": self.settings.google_client_id,
                "client_secret": self.settings.google_client_secret,
                "redirect_uri": REDIRECT_URI, "code": code,
                "grant_type": "authorization_code",
            })
            # Respect granular consent: never silently run with partial privileges.
            if not set(SCOPES).issubset(set(tokens.get("scope", "").split())):
                raise CalendarError("Both read-only Calendar permissions are required; reconnect.")
            async with self.sessions() as session:
                credential = await session.get(GoogleCredential, uid)
                if credential is None or credential.generation != generation:
                    raise CalendarError("This connection was disconnected or superseded; reconnect.")
                refresh = tokens.get("refresh_token")
                if not refresh and not credential.refresh_token:
                    raise CalendarError("Google did not grant offline access; reconnect and allow consent.")
                values = self._token_values(tokens, cipher)
                if refresh:
                    values["refresh_token"] = cipher.encrypt(refresh)
                changed = await session.execute(update(GoogleCredential).where(
                    GoogleCredential.user_id == uid, GoogleCredential.generation == generation,
                ).values(**values))
                if changed.rowcount != 1:
                    raise CalendarError("Google connection changed; reconnect.")
                await session.commit()
        return uid

    @staticmethod
    def _token_values(tokens: dict, cipher: TokenCipher) -> dict:
        access = tokens.get("access_token")
        if not isinstance(access, str) or not access:
            raise CalendarError("Google did not return valid access credentials; reconnect.")
        try:
            lifetime = max(0, int(tokens.get("expires_in", 3600)))
        except (ValueError, TypeError, OverflowError):
            raise CalendarError("Google returned invalid credential expiry.") from None
        # Avoid datetime overflow even for a malformed response.
        lifetime = min(lifetime, 86400 * 365)
        return {"access_token": cipher.encrypt(access),
                "expires_at": _now() + dt.timedelta(seconds=lifetime)}

    async def _callback(self, request: web.Request) -> web.Response:
        # Reject non-local/host-header attacks and duplicate query parameters.
        if (request.remote not in ("127.0.0.1", "::1") or
                request.host not in ("localhost:8080", "127.0.0.1:8080") or
                any(len(request.query.getall(key, [])) > 1 for key in ("state", "code", "error"))):
            return web.Response(status=400, text="Invalid local Google callback.")
        try:
            await self.complete_oauth(request.query.get("state", ""), request.query.get("code"),
                                      denied="error" in request.query)
            text, status = "Google Calendar connected. Return to Telegram and choose calendars.", 200
        except CalendarError as exc:
            text, status = str(exc), 400
        except Exception:
            # aiohttp must not log the callback URL or an exception containing a code.
            text, status = "Google connection failed. Return to Telegram and reconnect.", 400
        return web.Response(status=status, text=text, headers={
            "Cache-Control": "no-store", "Referrer-Policy": "no-referrer",
            "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'",
        })

    async def _access_token(self, uid: int) -> str:
        cipher = self._check_enabled()
        async with self.sessions() as session:
            credential = await session.get(GoogleCredential, uid)
            if credential is None or not credential.refresh_token:
                raise CalendarError("Connect Google Calendar first.")
            if (credential.access_token and credential.expires_at and
                    credential.expires_at > _now() + dt.timedelta(seconds=60)):
                return cipher.decrypt(credential.access_token)
            generation = credential.generation
            refresh = cipher.decrypt(credential.refresh_token)
        tokens = await self._request("POST", TOKEN_URL, data={
            "client_id": self.settings.google_client_id,
            "client_secret": self.settings.google_client_secret,
            "refresh_token": refresh, "grant_type": "refresh_token",
        })
        values = self._token_values(tokens, cipher)
        if tokens.get("refresh_token"):
            values["refresh_token"] = cipher.encrypt(tokens["refresh_token"])
        async with self.sessions() as session:
            changed = await session.execute(update(GoogleCredential).where(
                GoogleCredential.user_id == uid, GoogleCredential.generation == generation,
            ).values(**values))
            if changed.rowcount != 1:
                raise CalendarError("Google connection changed; reconnect.")
            await session.commit()
        return tokens["access_token"]

    async def _pages(self, path: str, access: str, params: dict | None = None,
                     *, metadata: dict | None = None) -> list[dict]:
        params = dict(params or {})
        items, seen = [], set()
        while True:
            page = await self._request("GET", API_URL + path, params=params,
                                       headers={"Authorization": "Bearer " + access})
            if metadata is not None and page.get("timeZone"):
                metadata["timeZone"] = page["timeZone"]
            entries = page.get("items", [])
            if not isinstance(entries, list):
                raise CalendarError("Google returned an invalid calendar page.")
            items.extend(entries)
            token = page.get("nextPageToken")
            if not token:
                return items
            if token in seen:
                raise CalendarError("Google returned an invalid pagination token.")
            seen.add(token)
            params["pageToken"] = token

    async def calendars(self, uid: int) -> list[CalendarInfo]:
        async with self._lock(uid):
            access = await self._access_token(uid)
            items = await self._pages("/users/me/calendarList", access)
            async with self.sessions() as session:
                selected = set(await session.scalars(select(GoogleCalendarSelection.calendar_id).where(
                    GoogleCalendarSelection.user_id == uid)))
            return [CalendarInfo(item["id"], item.get("summary", "Calendar"),
                                 item.get("timeZone", "UTC"), item["id"] in selected)
                    for item in items if item.get("id") and not item.get("deleted")]

    async def select_calendar(self, uid: int, calendar_id: str, selected: bool = True) -> None:
        self._check_enabled()
        # Validate calendar ownership/access against Google's list, not arbitrary IDs.
        choices = await self.calendars(uid) if selected else []
        choice = next((item for item in choices if item.id == calendar_id), None)
        if selected and choice is None:
            raise CalendarError("Calendar is not available to this Google account.")
        async with self._lock(uid), self.sessions() as session:
            credential = await session.get(GoogleCredential, uid)
            if credential is None or not credential.refresh_token:
                raise CalendarError("Connect Google Calendar first.")
            await session.execute(delete(GoogleCalendarSelection).where(
                GoogleCalendarSelection.user_id == uid,
                GoogleCalendarSelection.calendar_id == calendar_id,
            ))
            if selected:
                session.add(GoogleCalendarSelection(user_id=uid, calendar_id=calendar_id,
                                                     summary=choice.summary, timezone=choice.timezone))
            await session.commit()

    async def snapshot(self, uid: int, *, now: dt.datetime | None = None) -> CalendarSnapshot:
        """Full paginated overlapping window; cancellations may have no start/end."""
        async with self._lock(uid):
            access = await self._access_token(uid)
            now = _utc(now) if now is not None else _now()
            start, end = now - dt.timedelta(days=1), now + dt.timedelta(days=90)
            async with self.sessions() as session:
                selected = list(await session.scalars(select(GoogleCalendarSelection).where(
                    GoogleCalendarSelection.user_id == uid).order_by(GoogleCalendarSelection.calendar_id)))
            events = []
            for calendar in selected:
                metadata = {}
                raw = await self._pages("/calendars/" + quote(calendar.calendar_id, safe="") + "/events",
                                        access, {"timeMin": start.isoformat() + "Z",
                                                 "timeMax": end.isoformat() + "Z",
                                                 "singleEvents": "true", "showDeleted": "true",
                                                 "maxResults": "2500"}, metadata=metadata)
                calendar_timezone = metadata.get("timeZone", calendar.timezone)
                for item in raw:
                    events.append(normalize_event(calendar.calendar_id, calendar_timezone, item))
            return CalendarSnapshot(events, tuple(c.calendar_id for c in selected), start, end)

    async def fetch_changes(self, uid: int, *, now: dt.datetime | None = None) -> CalendarSnapshot:
        """Alias for snapshot, NOT an incremental delta/sync-token feed."""
        return await self.snapshot(uid, now=now)

    async def disconnect(self, uid: int) -> None:
        """Always remove local secrets, even if Google revocation is unavailable.

        Imported schedule events are deliberately left intact. A revocation failure
        raises a safe error after local deletion so the UI can advise manual revoke.
        """
        cipher = self._check_enabled()
        async with self._lock(uid):
            token, unreadable = None, False
            async with self.sessions() as session:
                credential = await session.get(GoogleCredential, uid)
                if credential:
                    try:
                        token = cipher.decrypt(credential.refresh_token or credential.access_token)
                    except CalendarError:
                        unreadable = True
                await session.execute(delete(GoogleOAuthState).where(GoogleOAuthState.user_id == uid))
                await session.execute(delete(GoogleCalendarSelection).where(GoogleCalendarSelection.user_id == uid))
                await session.execute(delete(GoogleCredential).where(GoogleCredential.user_id == uid))
                await session.commit()
            if token:
                try:
                    await self._request("POST", REVOKE_URL, data={"token": token})
                except CalendarError:
                    raise CalendarError("Local Google credentials deleted. Revocation failed; remove access in your Google Account security settings.") from None
            if unreadable:
                raise CalendarError("Local Google credentials deleted. Remove access in your Google Account security settings.")


def normalize_event(calendar_id: str, calendar_timezone: str, item: dict) -> GoogleEvent:
    """Google instance IDs remain stable on moves; do not key on current start.

    All-day reminder time is 09:00 in the calendar's IANA timezone. Its exclusive
    end stays midnight on Google's end date (multi-day events have one reminder).
    """
    event_id = item.get("id")
    if not isinstance(event_id, str) or not event_id:
        raise CalendarError("Google returned an event without an identity.")
    external_uid = "gcal:" + hashlib.sha256((calendar_id + "\0" + event_id).encode()).hexdigest()
    cancelled = item.get("status") == "cancelled"
    start_data, end_data = item.get("start", {}), item.get("end", {})
    all_day = "date" in start_data
    timezone = calendar_timezone or "UTC"
    try:
        zone = ZoneInfo(timezone)
        def parse(data, *, start=False):
            if "dateTime" in data:
                value = dt.datetime.fromisoformat(data["dateTime"].replace("Z", "+00:00"))
                if value.tzinfo is None:
                    value = value.replace(tzinfo=ZoneInfo(data.get("timeZone", timezone)))
                return _utc(value)
            if "date" in data:
                time = dt.time(9) if start else dt.time()
                return _utc(dt.datetime.combine(dt.date.fromisoformat(data["date"]), time, zone))
            if cancelled:
                return None
            raise ValueError("missing event time")
        start_utc, end_utc = parse(start_data, start=True), parse(end_data)
    except (ValueError, TypeError, ZoneInfoNotFoundError, KeyError):
        raise CalendarError("Google returned an unsupported event date or timezone.") from None
    return GoogleEvent(external_uid, calendar_id, event_id,
                       str(item.get("summary") or "(Untitled)")[:200],
                       "\n".join(str(item[key]) for key in ("description", "location") if item.get(key))[:2500],
                       start_utc, end_utc, timezone, all_day, cancelled)
