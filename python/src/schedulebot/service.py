"""Offline, transactional scheduling API (no Telegram or network calls).

Pass an AsyncSession to every helper and commit in the caller, preferably with
``async with session.begin()``. Helpers flush but never commit. DB/DTO timestamps
are naive UTC; ``now`` also accepts aware datetimes. Event ``local_datetime`` is
naive wall time in the supplied IANA timezone, at minute precision (ambiguous
hours use fold=0; nonexistent hours are rejected).

``collect_due`` is a single polling writer: it catches up after downtime and
returns the durable, ready, *undelivered* outbox. Commit before sending, then call
``mark_delivered(..., version=item.delivery_version)`` after successful delivery.
A failed send remains retryable. Delivery is at-least-once: no database can make
an external Telegram send atomic with its commit. Coordinate UI/worker delivery
per user; the version token prevents a stale send acknowledging a newer snooze.

Acknowledgement and snooze apply to one alert, never future event-time alerts.
Snooze hides that alert for ten minutes. Pending lists also
include delivered-but-unacknowledged items. Event lists include upcoming events
only, sorted by next EVENT time, never by reminder time, with at most 12 rows.
"""

import datetime as dt
from dataclasses import dataclass
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import case, delete, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from .models import (
    ChatState,
    Event,
    EventSchedule,
    Notification,
    Occurrence,
    OccurrenceReminder,
    Reminder,
    User,
)
from .recurrence import EventSpec, materialize_occurrences, next_occurrence

UTC = dt.timezone.utc
SNOOZE_MINUTES = 10


@dataclass(frozen=True)
class EventDetails:
    id: int
    user_id: int
    title: str
    detail: str
    local_datetime: dt.datetime
    timezone: str
    recurrence: str
    reminder_minutes: int
    next_fire_utc: dt.datetime | None
    reminder_offsets: tuple[int, ...] = ()
    source: str = "manual"


@dataclass(frozen=True)
class NotificationDetails:
    id: int
    user_id: int
    event_id: int
    occurrence_id: int
    title: str
    fire_utc: dt.datetime
    due_at: dt.datetime
    arrived_at: dt.datetime
    snoozed_until: dt.datetime | None
    delivered: bool
    delivery_version: int


def _utc(value: dt.datetime | None = None) -> dt.datetime:
    if value is None:
        value = dt.datetime.now(UTC)
    if value.tzinfo is not None:
        value = value.astimezone(UTC).replace(tzinfo=None)
    return value


def _aware(value: dt.datetime) -> dt.datetime:
    return _utc(value).replace(tzinfo=UTC)


def _validate(title, local_datetime, timezone, recurrence, reminder_minutes, detail):
    title = title.strip()
    if not title or len(title) > 200:
        raise ValueError("title must contain 1..200 characters")
    if len(detail) > 2500:
        raise ValueError("detail must contain at most 2500 characters")
    if recurrence not in {"none", "daily", "weekly", "monthly"}:
        raise ValueError("unsupported recurrence")
    if (not isinstance(reminder_minutes, int) or isinstance(reminder_minutes, bool)
            or not 0 <= reminder_minutes <= 525600):
        raise ValueError("reminder_minutes must be an integer from 0 to 525600")
    if (local_datetime.tzinfo is not None or local_datetime.second
            or local_datetime.microsecond):
        raise ValueError("local_datetime must be naive and at minute precision")
    try:
        zone = ZoneInfo(timezone)
    except (ZoneInfoNotFoundError, ValueError, TypeError) as exc:
        raise ValueError("invalid IANA timezone") from exc
    local_datetime = local_datetime.replace(fold=0)
    first = local_datetime.replace(tzinfo=zone).astimezone(UTC)
    if first.astimezone(zone).replace(tzinfo=None) != local_datetime:
        raise ValueError("local_datetime does not exist in this timezone")
    return title, first.replace(tzinfo=None)


async def _owned_event(session, user_id, event_id):
    return await session.scalar(
        select(Event).where(Event.id == event_id, Event.user_id == user_id)
    )


async def _zone_name(session, event):
    schedule = await session.get(EventSchedule, event.id)
    if schedule is not None:
        return schedule.timezone
    # Legacy events acquire a per-event timezone when the worker first sees them.
    user = await session.get(User, event.user_id)
    return (user.timezone if user else None) or "UTC"


def _spec(event, zone):
    first_local = _aware(event.first_fire_utc).astimezone(zone)
    detail = None
    if event.recurrence == "weekly":
        detail = event.detail_weekday
        if detail is None:
            detail = first_local.weekday()
    elif event.recurrence == "monthly":
        detail = event.detail_day
        if detail is None:
            detail = first_local.day
    return EventSpec(
        time_of_day=dt.time.fromisoformat(event.time_of_day),
        recurrence=event.recurrence,
        detail=detail,
        first_fire_utc=_aware(event.first_fire_utc),
    )


async def _details(session, event, now):
    zone_name = await _zone_name(session, event)
    zone = ZoneInfo(zone_name)
    fire = next_occurrence(
        None, _spec(event, zone), zone,
        after=_aware(now) - dt.timedelta(microseconds=1),
    )
    offsets = tuple(await session.scalars(
        select(Reminder.offset_minutes).where(Reminder.event_id == event.id)
        .order_by(Reminder.offset_minutes, Reminder.id)
    ))
    offset = min(offsets, default=0)
    return EventDetails(
        id=event.id, user_id=event.user_id, title=event.title, detail=event.detail,
        local_datetime=_aware(event.first_fire_utc).astimezone(zone).replace(tzinfo=None),
        timezone=zone_name, recurrence=event.recurrence,
        reminder_minutes=-(offset or 0), next_fire_utc=_utc(fire) if fire else None,
        reminder_offsets=offsets, source=event.source,
    )


async def create_event(
    session: AsyncSession, user_id: int, *, title: str,
    local_datetime: dt.datetime, timezone: str, recurrence: str = "none",
    reminder_minutes: int = 10, detail: str = "",
    advance_minutes: tuple[int, ...] | None = None,
) -> EventDetails:
    """Create an event with an immutable at-time reminder and advance reminders."""
    advances = _advances(advance_minutes, reminder_minutes)
    title, first = _validate(
        title, local_datetime, timezone, recurrence, reminder_minutes, detail
    )
    if await session.get(User, user_id) is None:
        raise ValueError("owner does not exist")
    event = Event(
        user_id=user_id, title=title, detail=detail,
        time_of_day=local_datetime.strftime("%H:%M"), recurrence=recurrence,
        detail_weekday=local_datetime.weekday() if recurrence == "weekly" else None,
        detail_day=local_datetime.day if recurrence == "monthly" else None,
        first_fire_utc=first,
    )
    session.add(event)
    await session.flush()
    session.add_all([
        EventSchedule(event_id=event.id, timezone=timezone),
        *[Reminder(event_id=event.id, offset_minutes=offset) for offset in (0, *[-n for n in advances])],
    ])
    await session.flush()
    return await _details(session, event, _utc())


async def update_event(
    session: AsyncSession, user_id: int, event_id: int, *, title: str,
    local_datetime: dt.datetime, timezone: str, recurrence: str = "none",
    reminder_minutes: int = 10, detail: str = "",
    advance_minutes: tuple[int, ...] | None = None,
) -> EventDetails | None:
    """Replace event input. Preserve acknowledged history and cosmetic-edit state.

    A schedule change regenerates unacknowledged occurrences/reminders, removing
    stale pending notifications. Already acknowledged occurrence instants never
    replay. Cosmetic changes preserve delivery, pending, and snooze state.
    """
    event = await _owned_event(session, user_id, event_id)
    if event is None:
        return None
    title, first = _validate(
        title, local_datetime, timezone, recurrence, reminder_minutes, detail
    )
    advances = _advances(advance_minutes, reminder_minutes)
    wanted_offsets = {0, *[-n for n in advances]}
    zone_name = await _zone_name(session, event)
    reminders = list((await session.scalars(
        select(Reminder).where(Reminder.event_id == event_id).order_by(Reminder.id)
    )).all())
    changed = (
        event.first_fire_utc != first or event.time_of_day != local_datetime.strftime("%H:%M")
        or event.recurrence != recurrence or zone_name != timezone
        or event.detail_weekday != (local_datetime.weekday() if recurrence == "weekly" else None)
        or event.detail_day != (local_datetime.day if recurrence == "monthly" else None)
        or {r.offset_minutes for r in reminders} != wanted_offsets
    )
    event.title, event.detail = title, detail
    event.first_fire_utc = first
    event.time_of_day = local_datetime.strftime("%H:%M")
    event.recurrence = recurrence
    event.detail_weekday = local_datetime.weekday() if recurrence == "weekly" else None
    event.detail_day = local_datetime.day if recurrence == "monthly" else None
    schedule = await session.get(EventSchedule, event_id)
    if schedule is None:
        schedule = EventSchedule(event_id=event_id, timezone=timezone)
        session.add(schedule)
    schedule.timezone = timezone
    if changed:
        await session.execute(delete(Occurrence).where(
            Occurrence.event_id == event_id,
            Occurrence.status.not_in(["acknowledged", "done"]),
        ))
        await session.execute(delete(Reminder).where(Reminder.event_id == event_id))
        session.add_all([Reminder(event_id=event_id, offset_minutes=offset) for offset in wanted_offsets])
        schedule.collected_through = None
    await session.flush()
    return await _details(session, event, _utc())


async def get_event(
    session: AsyncSession, user_id: int, event_id: int, *,
    now: dt.datetime | None = None,
) -> EventDetails | None:
    event = await _owned_event(session, user_id, event_id)
    return await _details(session, event, _utc(now)) if event is not None else None


async def _upcoming(session, user_id, now):
    events = (await session.scalars(select(Event).where(Event.user_id == user_id))).all()
    details = [await _details(session, event, now) for event in events]
    return sorted(
        (item for item in details if item.next_fire_utc is not None),
        key=lambda item: (item.next_fire_utc, item.id),
    )


async def list_events(
    session: AsyncSession, user_id: int, *, now: dt.datetime | None = None,
    limit: int = 12, offset: int = 0,
) -> list[EventDetails]:
    if limit < 0 or offset < 0:
        raise ValueError("limit and offset cannot be negative")
    items = await _upcoming(session, user_id, _utc(now))
    return items[offset:offset + min(limit, 12)]


async def count_events(
    session: AsyncSession, user_id: int, now: dt.datetime | None = None,
) -> int:
    return len(await _upcoming(session, user_id, _utc(now)))


async def delete_event(session: AsyncSession, user_id: int, event_id: int) -> bool:
    event = await _owned_event(session, user_id, event_id)
    if event is None:
        return False
    await session.delete(event)
    await session.flush()
    return True


async def _collect_event(session, event, now):
    schedule = await session.get(EventSchedule, event.id)
    if schedule is None:
        schedule = EventSchedule(event_id=event.id, timezone=await _zone_name(session, event))
        session.add(schedule)
        await session.flush()
    zone = ZoneInfo(schedule.timezone)
    reminders = list((await session.scalars(
        select(Reminder).where(Reminder.event_id == event.id)
    )).all())
    offsets = {r.offset_minutes for r in reminders}
    additions = []
    if 0 not in offsets:
        additions.append(0)
    if not any(offset < 0 for offset in offsets):
        additions.append(-10)
    for offset in additions:
        reminder = Reminder(event_id=event.id, offset_minutes=offset)
        session.add(reminder)
        reminders.append(reminder)
    if additions:
        await session.flush()
    # A reminder can become due while its EVENT is still in the future.
    lead = max(0, max(-reminder.offset_minutes for reminder in reminders))
    horizon = now + dt.timedelta(minutes=lead)
    occurrences = list((await session.scalars(
        select(Occurrence).where(Occurrence.event_id == event.id)
    )).all())
    lower = schedule.collected_through or event.first_fire_utc
    if horizon >= lower:
        fires = materialize_occurrences(
            _spec(event, zone), zone, _aware(horizon),
            [item.fire_utc for item in occurrences], now=_aware(lower),
        )
        for fire in fires:
            occurrence = Occurrence(event_id=event.id, fire_utc=_utc(fire))
            session.add(occurrence)
            occurrences.append(occurrence)
        schedule.collected_through = horizon
        await session.flush()
    existing = set((await session.execute(
        select(Notification.occurrence_id, Notification.reminder_id)
        .where(Notification.event_id == event.id)
    )).all())
    # Legacy sent links are imported as delivered, not sent a second time.
    links = {
        (link.occurrence_id, link.reminder_id): link
        for link in (await session.scalars(
            select(OccurrenceReminder).join(Occurrence)
            .where(Occurrence.event_id == event.id)
        )).all()
    }
    for occurrence in occurrences:
        if occurrence.is_cancelled or occurrence.status in {"acknowledged", "done"}:
            continue
        for reminder in reminders:
            key = (occurrence.id, reminder.id)
            if key in existing:
                continue
            link = links.get(key)
            due = occurrence.fire_utc + dt.timedelta(minutes=reminder.offset_minutes)
            session.add(Notification(
                user_id=event.user_id, event_id=event.id,
                occurrence_id=occurrence.id, reminder_id=reminder.id,
                due_at=due, delivered=bool(link and link.sent_at),
            ))
            existing.add(key)
    await session.flush()


def _ready(now):
    return (
        Notification.acknowledged.is_(False),
        Notification.arrived_at.is_not(None),
        Notification.arrived_at <= now,
        Notification.due_at <= now,
        or_(Notification.snoozed_until.is_(None), Notification.snoozed_until <= now),
        Occurrence.is_cancelled.is_(False),
        Occurrence.status.not_in(["acknowledged", "done"]),
    )


async def _notifications(session, now, user_id=None, undelivered_only=False):
    query = (
        select(Notification, Event.title, Occurrence.fire_utc)
        .join(Event, Event.id == Notification.event_id)
        .join(Occurrence, Occurrence.id == Notification.occurrence_id)
        .where(*_ready(now))
        .order_by(Notification.arrived_at.desc(), Notification.id.desc())
    )
    if user_id is not None:
        query = query.where(Notification.user_id == user_id, Event.user_id == user_id)
    if undelivered_only:
        query = query.where(Notification.delivered.is_(False))
    return [
        NotificationDetails(
            id=item.id, user_id=item.user_id, event_id=item.event_id,
            occurrence_id=item.occurrence_id, title=title, fire_utc=fire,
            due_at=item.due_at, arrived_at=item.arrived_at,
            snoozed_until=item.snoozed_until, delivered=item.delivered,
            delivery_version=item.delivery_version,
        )
        for item, title, fire in (await session.execute(query)).all()
    ]


async def _advance_ready(session, now, user_id=None):
    scope = [Notification.acknowledged.is_(False)]
    if user_id is not None:
        scope.append(Notification.user_id == user_id)
    # Logical arrival is due_at, not polling time: downtime preserves chronology.
    await session.execute(update(Notification).where(
        *scope, Notification.arrived_at.is_(None), Notification.due_at <= now,
    ).values(arrived_at=Notification.due_at))
    # Snooze expiry is a fresh arrival once. A later reminder still waits for due_at.
    await session.execute(update(Notification).where(
        *scope, Notification.snoozed_until <= now,
    ).values(arrived_at=case(
        (Notification.due_at > Notification.snoozed_until, Notification.due_at),
        else_=Notification.snoozed_until,
    ), snoozed_until=None))
    await session.flush()


async def collect_due(
    session: AsyncSession, now: dt.datetime,
) -> list[NotificationDetails]:
    """Catch up schedules; return ready unsent notifications, safe to retry.

    Use one polling writer and commit its transaction before external delivery.
    No delivered flags are set by collecting or rendering pending notifications.
    """
    now = _utc(now)
    events = (await session.scalars(select(Event).order_by(Event.id))).all()
    for event in events:
        await _collect_event(session, event, now)
    await _advance_ready(session, now)
    return await _notifications(session, now, undelivered_only=True)


async def list_pending(
    session: AsyncSession, user_id: int, now: dt.datetime,
) -> list[NotificationDetails]:
    """Ready items newest first, including delivered; mature persisted snoozes.

    This advances readiness of already materialized rows, without generating new
    occurrences. Like other helpers, it flushes but leaves commit to the caller.
    """
    now = _utc(now)
    await _advance_ready(session, now, user_id=user_id)
    return await _notifications(session, now, user_id=user_id)


async def _owned_notification(session, user_id, notification_id):
    return await session.scalar(
        select(Notification).join(Event, Event.id == Notification.event_id)
        .where(Notification.id == notification_id, Notification.user_id == user_id,
               Event.user_id == user_id)
    )


async def acknowledge(
    session: AsyncSession, user_id: int, notification_id: int,
) -> bool:
    """Acknowledge this alert only; future alerts for the occurrence still fire."""
    item = await _owned_notification(session, user_id, notification_id)
    if item is None:
        return False
    # Acknowledging an advance reminder must never suppress the event-time alert.
    item.acknowledged = True
    item.snoozed_until = None
    item.delivery_version += 1
    await session.flush()
    remaining = await session.scalar(select(Notification.id).where(
        Notification.occurrence_id == item.occurrence_id,
        Notification.acknowledged.is_(False),
    ).limit(1))
    if remaining is None:
        occurrence = await session.get(Occurrence, item.occurrence_id)
        occurrence.status = "acknowledged"
    await session.flush()
    return True


async def snooze(
    session: AsyncSession, user_id: int, notification_id: int, now: dt.datetime,
) -> bool:
    """Snooze this alert exactly ten minutes without moving future alerts."""
    item = await _owned_notification(session, user_id, notification_id)
    if item is None or item.acknowledged or item.arrived_at is None:
        return False
    item.snoozed_until = _utc(now) + dt.timedelta(minutes=SNOOZE_MINUTES)
    item.delivered = False
    item.delivery_version += 1
    await session.flush()
    return True


async def mark_delivered(
    session: AsyncSession, user_id: int, notification_id: int, *, version: int,
) -> bool:
    """Mark only the generation actually sent; stale sends cannot consume snooze."""
    result = await session.execute(update(Notification).where(
        Notification.id == notification_id, Notification.user_id == user_id,
        Notification.acknowledged.is_(False), Notification.arrived_at.is_not(None),
        Notification.snoozed_until.is_(None), Notification.delivery_version == version,
    ).values(delivered=True))
    await session.flush()
    return bool(result.rowcount)


async def get_chat_state(session: AsyncSession, user_id: int) -> ChatState | None:
    return await session.get(ChatState, user_id)


async def save_chat_state(
    session: AsyncSession, user_id: int, *, chat_id: int, display_name: str,
    main_message_id: int | None = None, notification_message_id: int | None = None,
) -> ChatState:
    """Replace persisted chat fields; returned model can also be mutated directly."""
    state = await get_chat_state(session, user_id)
    if state is None:
        state = ChatState(user_id=user_id, chat_id=chat_id)
        session.add(state)
    state.chat_id, state.display_name = chat_id, display_name
    state.main_message_id = main_message_id
    state.notification_message_id = notification_message_id
    await session.flush()
    return state


def _advances(values, default=10):
    values = tuple(values) if values is not None else (default or 10,)
    if not 1 <= len(values) <= 4 or any(type(n) is not int or not 1 <= n <= 525600 for n in values):
        raise ValueError("choose 1..4 advance reminders, each 1..525600 minutes")
    return tuple(sorted(set(values)))


async def patch_event(session, user_id, event_id, **changes):
    """Change individual fields, retaining other values and original timezone."""
    item = await get_event(session, user_id, event_id)
    if item is None:
        return None
    if item.source == "google" and set(changes) - {"advance_minutes"}:
        raise ValueError("Google event fields must be edited in Google Calendar")
    if set(changes) <= {"title", "detail"}:
        event = await _owned_event(session, user_id, event_id)
        title = changes.get("title", item.title)
        detail = changes.get("detail", item.detail)
        _validate(title, item.local_datetime, item.timezone, item.recurrence, item.reminder_minutes, detail)
        event.title, event.detail = title.strip(), detail
        await session.flush()
        return await get_event(session, user_id, event_id)
    if set(changes) == {"advance_minutes"}:
        advances = _advances(changes["advance_minutes"])
        rows = list(await session.scalars(select(Reminder).where(Reminder.event_id == event_id)))
        desired = {0, *[-n for n in advances]}
        current = {r.offset_minutes for r in rows}
        for row in rows:
            if row.offset_minutes not in desired:
                await session.delete(row)
        for offset in desired - current:
            session.add(Reminder(event_id=event_id, offset_minutes=offset))
        await session.flush()
        return await get_event(session, user_id, event_id)
    data = dict(title=item.title, detail=item.detail, local_datetime=item.local_datetime,
                timezone=item.timezone, recurrence=item.recurrence,
                advance_minutes=tuple(-o for o in item.reminder_offsets if o < 0) or (10,))
    data.update(changes)
    return await update_event(session, user_id, event_id, **data)
