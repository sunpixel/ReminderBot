# Schedulebot (Python)

A timezone-aware Telegram reminder-bot project using
**python-telegram-bot 22.8**, the latest stable PyPI release checked for this
migration. Requires Python 3.11+.

## License

**Proprietary — All Rights Reserved.** This project is not open source.
Copying, forking, modification, redistribution, use, and sale require prior
written permission, except where applicable law or hosting-platform terms
provide otherwise. See [LICENSE](LICENSE) for the full terms.

Public hosting on GitHub may permit viewing and forking under GitHub's Terms
of Service; this notice does not override those rights.

## Install and run

From the repository root, enter the `python/` directory and create a virtual environment.
Run the remaining commands in this README from that directory:

```bash
cd python
python -m venv .venv
```

Activate the virtual environment:

- Windows PowerShell: `.venv\Scripts\Activate.ps1`
- Windows Git Bash: `source .venv/Scripts/activate`
- Linux/macOS: `source .venv/bin/activate`

Then install the project:

```bash
python -m pip install -e ".[dev]"
```

If `python/.env` does not already exist, copy `python/.env.example` to
`python/.env` and fill in `BOT_TOKEN` using the token from BotFather.
Never commit or share this token.
Existing `.env` files and SQLite databases can be kept unchanged.

```bash
python -m schedulebot.main
```

The bot uses long polling. Run only one polling process per token; stop it
with Ctrl+C. No webhook server, aiogram, or additional PTB extras are needed.

Alternatively, dependency-only installations can use
`python -m pip install -r requirements-dev.txt`; in that case set
`PYTHONPATH=src` before running the module, or install the project with
`python -m pip install -e .`.

## Docker deployment

The included [`Dockerfile`](python/Dockerfile) and [`compose.yaml`](python/compose.yaml)
run the bot as an unprivileged
user and mount a named Docker volume at `/data`. SQLite is configured as
`/data/schedule.sqlite3`, so the database and its WAL files survive container
recreation and image updates.

1. Put the real token in `.env` (the Compose file passes it to the container).
2. Start the service:

   ```bash
   docker compose up -d --build
   ```

3. Follow logs:

   ```bash
   docker compose logs -f schedulebot
   ```

4. Stop the bot without deleting data:

   ```bash
   docker compose down
   ```

5. Back up the database while the service is stopped:

   ```bash
   docker compose down
   docker run --rm -v schedulebot-data:/data -v "$PWD":/backup alpine \
     tar -czf /backup/schedulebot-data.tar.gz -C /data .
   ```

Do not use `docker compose down -v` unless you intentionally want to delete
the database volume. Run only one bot container for a Telegram token. SQLite
is appropriate for this single-container workload; use PostgreSQL before
running multiple bot replicas.

## Configuration

| Variable | Default / requirement | Description |
| --- | --- | --- |
| `BOT_TOKEN` | Required | Telegram bot token |
| `DB_PATH` | `schedule.sqlite3` | SQLite file, relative to the working directory |
| `WIZARD_TIMEOUT_SECONDS` | `600` | Lifetime of an in-progress wizard |
| `POLL_INTERVAL_SECONDS` | `30` | How often the persistent reminder queue is checked (seconds) |
| `GOOGLE_CLIENT_ID` / `GOOGLE_CLIENT_SECRET` / `GOOGLE_TOKEN_KEY` | Optional | Local read-only Google Calendar connection; see setup below |

## Current functionality

- Private-chat interface: one tracked bot message, edited in place, with inline
  navigation. Processed commands and typed input are deleted when Telegram permits.
  `/start` also removes the old reply keyboard. Old, untracked chat history is not
  automatically purged.
- `/start`: pick English, Russian, or Spanish, then a timezone. Existing events
  retain their original timezone when your default timezone changes.
- Guided creation includes optional multiline notes (up to 2500 characters),
  date/time, recurrence, advance reminders, and confirmation before saving.
  Offline natural-language creation supports EN/RU/ES; no external AI service.
- Display dates use **DD-MM-YYYY HH:MM**. Explicit date entry also accepts
  `YYYY-MM-DD HH:MM` and `DD.MM.YYYY HH:MM`, plus weekday/tomorrow/relative input.
- Every event has a mandatory event-time reminder plus at least one advance
  reminder (10 minutes by default). Choose preset intervals or enter 1–4 custom
  positive minute values, e.g. `10, 60`. The event-time reminder cannot be disabled.
- Choose once/daily/weekly/monthly recurrence. Nonexistent DST times are rejected;
  repeated clock times use the first occurrence.
- My events: 12 upcoming events per page, ordered by event time, with title first
  and date second. Open details for full notes. **Edit** offers individual controls
  for title, notes, date/time, timezone, recurrence, and advance reminders.
  Title/notes edits preserve reminder state. Delete requires confirmation and
  removes a manual event's whole recurring series.
- A separate notification digest mentions the user and combines pending alerts,
  newest arrival first, with 12 alerts per page and links to full event details.
  Each alert has independent **Acknowledge** and **Remind in 10 minutes** controls:
  handling an advance alert never suppresses the mandatory event-time alert.
- New arrivals delete/replace the old digest with a non-silent message; other
  actions edit it quietly. Snoozes, saved reminders, and tracked message IDs
  survive restarts. Failed deliveries retry.
- Every screen includes **Home / Cancel** to discard incomplete input without
  deleting saved events.

## Google Calendar (local test environment)

Follow [GOOGLE_CALENDAR.md](GOOGLE_CALENDAR.md) to enable the Calendar API,
configure a Google OAuth Web application client, and add the three optional
Google settings to `python/.env`. Install updated dependencies, then restart the
bot. No Google configuration is needed for ordinary manually created events.

In Telegram, open **Settings → Calendars → Connect Google**. Open the connection
link **on the computer running the bot**, authorize read-only access, return to
Calendars, select calendars, and press **Sync now**. Automatic sync runs every
five minutes while the bot is running.

- Imports the rolling window from one day ago to 90 days ahead. Repeated syncs
  update rather than duplicate events; complete snapshots reconcile cancellations
  and missing events only within selected calendars and that window.
- Recurring Google events are expanded into separate imported instances. All-day
  events remind once at **09:00 in the calendar timezone**.
- Edit imported event content in Google Calendar; bot advance reminders remain
  configurable. This is **Google → bot only**, never writes back to Google.
- Deselecting/disconnecting keeps imported events and their bot reminders.
  Deleting an imported event in the bot does not delete it in Google, so it can
  return on a later sync while that calendar remains selected.
- Phone events must belong to a calendar synchronized with the connected Google
  account. This does not directly read iCloud-only or device-only calendars.
- The OAuth callback listens only on `127.0.0.1:8080`, using
  `http://localhost:8080/oauth/google/callback`. Opening the sign-in link on a
  phone will not work in this local setup. No public callback server is started.

Run only one polling process per token and database. Telegram notification/mute
settings control popups. Telegram may refuse deleting old messages; this can
prevent replacing a very old notification digest until the old message is removed.
Delivery is at-least-once: a crash between Telegram sending and the database commit
can cause a repeat. There are no new required environment variables. New tables
are added automatically without deleting existing event/user tables.

Wizard state lives in memory and is lost on restart. Expired states are
removed before handling the next user update. Saved events, reminders, message IDs,
and user settings remain in SQLite.


## Tests

```bash
python -m pytest -q
```

PTB integration tests use a fake Bot API transport and real update dispatch;
they do not access Telegram or require a real token. Application startup
initializes SQLite through PTB's `post_init` hook, and shutdown disposes the
engine. The entry point explicitly creates an event loop for Python 3.14
compatibility and disables unsupported Windows signal handlers.
