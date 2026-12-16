# Google Calendar: local, read-only test setup

The optional integration reads calendars from Google and imports selected events into the bot. It never creates, updates, or deletes Google calendars or events. OAuth consent, token refresh, and revocation use Google identity endpoints; all Calendar API requests are read-only `GET` requests.

## Local computer only

Run the bot directly on your computer and **open the connection link in a browser on that same computer**. A phone browser points `localhost` at the phone, not the computer running the bot. This is local testing, not a hosted OAuth service. The callback listens only on IPv4 loopback `127.0.0.1:8080`, with registered redirect URI `http://localhost:8080/oauth/google/callback`.

Do not expose port 8080 on your network or put this listener behind a public reverse proxy. Keep connection links private: a link authorizes the Telegram user who requested it, even if someone else opens it. Only connect your own Google account to your own bot user.

## Google Cloud configuration

1. Create or choose a Google Cloud project and enable the **Google Calendar API**.
2. Configure the Google Auth Platform OAuth consent screen (branding, audience, and data access). For an external application in **Testing**, add your Google account to the test users list.
3. Add exactly these scopes to the requested data access:
   - `https://www.googleapis.com/auth/calendar.calendarlist.readonly`
   - `https://www.googleapis.com/auth/calendar.events.readonly`
4. Create an OAuth client ID of type **Web application**. Add this **Authorized redirect URI**, exactly, with no trailing slash: `http://localhost:8080/oauth/google/callback`. No JavaScript origins are needed for this server-side flow.
5. Copy the client ID and client secret to your local `python/.env`. Do not commit this file or downloaded OAuth client configuration.

Install the updated runtime dependencies from the `python` directory:

```sh
python -m pip install -r requirements.txt
```

Generate a token encryption key locally:

```sh
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

Add the following to `python/.env` alongside your existing `BOT_TOKEN`:

```dotenv
GOOGLE_CLIENT_ID=your-web-client-id.apps.googleusercontent.com
GOOGLE_CLIENT_SECRET=your-client-secret
GOOGLE_TOKEN_KEY=the-generated-Fernet-key
```

All three values are optional: without all three, the integration is disabled and ordinary bot functions continue to work. A configured but malformed Fernet key is rejected safely. Keep the same key across restarts; changing or losing it makes saved credentials unreadable. Restrict the `.env`, SQLite database, and backups to your OS account. Tokens are encrypted in SQLite, but readable with both that database and the Fernet key. This does not encrypt imported event text.

## Connect and test

1. Start the bot normally, completing your language/timezone setup if necessary.
2. Open **Settings → Calendars → Connect Google** in your private bot conversation. Open/copy it into a browser **on the bot computer** and approve both read-only permissions.
3. Return to Telegram and list/select calendars to import. Selection is explicit and persisted separately for each Telegram user; no calendar is automatically selected.
4. Press **Sync now**. Automatic sync also runs every five minutes while the bot is running. Confirm timed, recurring, and all-day test events appear. Change or cancel an event in Google Calendar and sync again to reconcile it.
5. Disconnect when finished. Local credentials, pending OAuth states, and calendar selections are deleted. Existing imported bot events are **not** automatically deleted. If revocation cannot reach Google, remove the application manually in your Google Account third-party connections/security settings.

OAuth requests ask for offline access and explicit consent, so access tokens refresh without leaving a browser open. An external consent application in Testing using Calendar scopes commonly receives refresh tokens that expire after seven days. Revoked/expired credentials, declined permissions, unavailable calendars, and network failures require retrying or reconnecting; they never produce an incomplete snapshot that could be mistaken for deleted events.

A new connection link invalidates older unused links for that Telegram user. Links expire after ten minutes and are consumed once, including declined consent or failed code exchange. Request a fresh link after a failed attempt. State is random, stored only as a hash, bound to the requesting Telegram user, and consumed with an atomic database operation to reject simultaneous callback replay. Callback access logging is disabled and credentials are never logged by this integration. Do not enable HTTP trace tooling that captures headers or bodies.

## Event/time and synchronization policy

- Each successful sync fetches **all pages** for each selected calendar, covering events overlapping now minus one day to now plus 90 days. Recurring events are expanded with `singleEvents=true`; each instance becomes one non-recurring imported occurrence. This is a rolling full-window snapshot, not an incremental `syncToken` feed or a complete backup.
- Deselecting a calendar stops synchronization but keeps previously imported bot events and their reminders. Delete unwanted imported events in the bot if needed. Disconnecting also keeps imports.
- Cancellation tombstones are included. A cancelled event may contain only an identity, with no start/end. Deletions/moved-out events can also be detected by absence in a complete snapshot, but only within its selected calendars/window. Never reconcile against partial/failed requests.
- Identity is `gcal:` plus SHA-256 of the calendar ID, a separator, and the Google event/instance ID. Rescheduling preserves identity; different calendars cannot collide merely because they contain the same event ID.
- Timed events respect explicit timezone offsets. DTO timestamps are naive UTC to match the schedule service; the bot displays them in its user timezone. The current API response calendar timezone is used for all-day events, falling back to persisted selection metadata.
- **All-day events fire once at 09:00 in the calendar timezone**, including DST rules, not 09:00 in the bot user timezone. Multi-day events fire once on the first day. The DTO end is the exclusive end-date midnight, not another reminder. The all-day flag is preserved.
- Titles are limited to 200 characters; description and location are combined into the 2500-character detail field. Reminder preferences and import/reconciliation policy belong to the schedule service/UI layer.

## Connector API

`CalendarIntegration(settings, sessions)` in `schedulebot.google_calendar` exposes async `start()`, `stop()`, `connect_url(uid)`, `calendars(uid)`, `select_calendar(uid, calendar_id, selected=True)`, `disconnect(uid)`, and `snapshot(uid, now=None)` / `fetch_changes(uid, now=None)`.

`start()`/`stop()` own the loopback listener and HTTP client, not the database. Initialize the existing database with `init_db()` first; new tables are additive. The callback handles authorization itself; no Telegram polling session is held open while a browser authorizes. Errors are safe `CalendarError` messages.

Snapshots have `events`, `selected_calendar_ids`, `window_start`, and `window_end`. Each event contains `external_uid`, `calendar_id`, `google_event_id`, `title`, `detail`, `start_utc`, `end_utc`, `timezone`, `all_day`, and `cancelled`. Cancelled start/end may be `None`. The service maps DTOs with `source="google"`; the connector never directly writes imported schedule events. `fetch_changes()` is a snapshot alias, not a delta feed.

Run offline tests without accounts, credentials, or bot network access:

```sh
cd python
python -m pytest tests/test_google_calendar.py
```

Official references:
- [OAuth web-server authorization, offline refresh, revocation](https://developers.google.com/identity/protocols/oauth2/web-server)
- [Calendar list and read-only scope](https://developers.google.com/workspace/calendar/api/v3/reference/calendarList/list)
- [Paginated event windows and cancellations](https://developers.google.com/workspace/calendar/api/v3/reference/events/list)
- [Event resources and recurring instance identity](https://developers.google.com/workspace/calendar/api/v3/reference/events)
