# Schedulebot (Python)

A timezone-aware Telegram reminder-bot project using
**python-telegram-bot 22.8**, the latest stable PyPI release checked for this
migration. Requires Python 3.11+.

## Install and run

From this `python/` directory:

```bash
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

If `.env` does not already exist, copy `.env.example` to `.env` and fill in
`BOT_TOKEN` using the token from BotFather. Never commit or share this token.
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

The included `Dockerfile` and `compose.yaml` run the bot as an unprivileged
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

| --- | --- | --- |
| `BOT_TOKEN` | Required | Telegram bot token |
| `DB_PATH` | `schedule.sqlite3` | SQLite file, relative to the working directory |
| `WIZARD_TIMEOUT_SECONDS` | `600` | Lifetime of an in-progress wizard |
| `POLL_INTERVAL_SECONDS` | `30` | Reserved for future reminder scheduling; not the Telegram polling interval |

## Current functionality

- `/start`: pick English, Russian, or Spanish, then a timezone.
- `/timezone`: choose a common IANA zone or search by city/name.
- `/settings` or the localized Settings keyboard button: change language/timezone.
- `/cancel` or a localized Cancel button: discard the active wizard.
- SQLite persistence for user settings; isolated async sessions per handled update.
- Framework-independent event parser, recurrence engine, models, and wizard store.

**Not implemented yet:** the Create event/My events menu actions and reminder
delivery. These were already unfinished before the framework migration; the
migration does not add those features. The corresponding future create-event
test module remains skipped.

Wizard state lives in memory and is lost on restart. Expired states are
removed before handling the next user update. Saved user settings remain in SQLite.
The database schema is unchanged by this migration.

## Tests

```bash
python -m pytest -q
```

PTB integration tests use a fake Bot API transport and real update dispatch;
they do not access Telegram or require a real token. Application startup
initializes SQLite through PTB's `post_init` hook, and shutdown disposes the
engine. The entry point explicitly creates an event loop for Python 3.14
compatibility and disables unsupported Windows signal handlers.
