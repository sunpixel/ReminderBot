"""Reconcile successful Google snapshots into durable local reminder events."""
import asyncio
import logging
from datetime import timezone
from zoneinfo import ZoneInfo

from sqlalchemy import select

from . import service
from .models import Event, EventSchedule, GoogleCredential, GoogleEventImport
from .google_calendar import CalendarError

logger = logging.getLogger(__name__)
UTC = timezone.utc


async def reconcile_snapshot(session, uid, snapshot):
    """Apply only a complete snapshot, scoped to its selected calendars/window.

    Google expands recurrence instances; each instance has a stable external UID
    and is a one-off local event. Repeated snapshots preserve reminder settings.
    """
    existing = {e.external_uid: e for e in await session.scalars(
        select(Event).where(Event.user_id == uid, Event.source == "google"))}
    memberships = {m.event_id: m for m in await session.scalars(
        select(GoogleEventImport).join(Event).where(Event.user_id == uid))}
    seen = set()
    for remote in snapshot.events:
        seen.add(remote.external_uid)
        event = existing.get(remote.external_uid)
        if remote.cancelled:
            if event is not None:
                await session.delete(event)
            continue
        if remote.start_utc is None:
            continue
        local = remote.start_utc.replace(tzinfo=UTC).astimezone(ZoneInfo(remote.timezone))
        local = local.replace(tzinfo=None, second=0, microsecond=0)
        first_utc = remote.start_utc.replace(second=0, microsecond=0)
        # Validate/import the explicit UTC instant, not an ambiguous local wall
        # time. Google may specify the second occurrence of a repeated hour.
        values = dict(title=(remote.title.strip() or "Untitled event")[:200],
                      detail=remote.detail[:2500], local_datetime=first_utc,
                      timezone="UTC", recurrence="none")
        if event is None:
            saved = await service.create_event(session, uid, **values)
            event = await session.get(Event, saved.id)
            event.source, event.external_uid = "google", remote.external_uid
        else:
            item = await service.get_event(session, uid, event.id)
            # Cosmetic updates must not disturb acknowledged/snoozed alerts.
            if event.first_fire_utc == first_utc and item.timezone == remote.timezone:
                event.title, event.detail = values["title"], values["detail"]
            else:
                await service.update_event(session, uid, event.id, **values,
                    advance_minutes=tuple(-o for o in item.reminder_offsets if o < 0) or (10,))
        event.time_of_day = local.strftime("%H:%M")
        schedule = await session.get(EventSchedule, event.id)
        schedule.timezone = remote.timezone
        existing[remote.external_uid] = event
        if event.id not in memberships:
            membership = GoogleEventImport(event_id=event.id, calendar_id=remote.calendar_id)
            session.add(membership)
            memberships[event.id] = membership
    # A successful full snapshot is authoritative only within its time window.
    # Unselected calendars and manual events are untouched.
    for external_uid, event in existing.items():
        membership = memberships.get(event.id)
        if (external_uid not in seen and membership is not None
                and membership.calendar_id in snapshot.selected_calendar_ids
                and snapshot.window_start <= event.first_fire_utc < snapshot.window_end):
            await session.delete(event)
    await session.flush()


async def sync_user(app, uid):
    from .interface import database_lock, user_lock
    # Separate snapshot DB sessions from the write transaction. Never hold a
    # SQLite write transaction while waiting for Google's network requests.
    async with user_lock(app, uid):
        snapshot = await app.bot_data["calendars"].snapshot(uid)
        async with database_lock(app), app.bot_data["sessions"]() as session:
            await reconcile_snapshot(session, uid, snapshot)
            await session.commit()


async def calendar_loop(app):
    while True:
        await asyncio.sleep(300)
        try:
            async with app.bot_data["sessions"]() as session:
                users = list(await session.scalars(select(GoogleCredential.user_id)))
            for uid in users:
                try:
                    await sync_user(app, uid)
                except CalendarError:
                    logger.warning("Calendar sync unavailable; reconnect or retry later")
        except asyncio.CancelledError:
            raise
        except Exception:
            # Calendar payloads and request exceptions can include private data.
            logger.warning("Calendar sync failed; will retry")
