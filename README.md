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

## Current functionality

- Private-chat interface: one tracked bot message, edited in place, with inline
  navigation. Processed commands and typed input are deleted when Telegram permits.
  `/start` also removes the old reply keyboard. Old, untracked chat history is not
  automatically purged.
- `/start`: pick English, Russian, or Spanish, then a timezone. Settings show and
  save language/timezone changes. Existing events retain their original timezone;
  a new timezone applies to newly created events (or an event saved through Edit).
- Create events with a guided flow or offline natural-language parsing in EN/RU/ES.
  Explicit dates (`YYYY-MM-DD HH:MM`, `DD.MM.YYYY HH:MM`), weekday names, tomorrow,
  and relative minutes are supported. Confirm before saving. No external AI service.
- Choose once/daily/weekly/monthly recurrence and one reminder offset (at event
  time, 10/30/60 minutes or one day before). Weekly/monthly repeats use the initial
  date's weekday/day. Nonexistent DST times are rejected at entry; repeated clock
  times use the first occurrence.
- My events: up to 12 upcoming events per page, sorted by the next event time,
  with previous/next buttons and owner-scoped details, Edit and confirmed Delete.
  Edit replaces the event schedule; Delete removes the entire recurring series.
- Persistent reminder polling, including overdue reminders after downtime.
  A separate notification digest mentions the user, groups pending notifications
  by event occurrence (newest arrival first), and links to event details. Up to
  12 groups per page, with Acknowledge and Remind in 10 minutes per occurrence.
- A new arrival deletes/replaces the previous digest with a non-silent message;
  acknowledgment, snoozing and pagination edit it quietly. Acknowledging a recurring
  event dismisses only that occurrence. Snoozes and tracked message IDs survive
  restarts. Delivery failures retry on subsequent polling ticks.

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
