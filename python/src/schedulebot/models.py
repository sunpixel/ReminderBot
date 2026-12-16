"""SQLAlchemy models. All datetimes are naive UTC."""

import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    ForeignKey,
    Integer,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"

    telegram_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    # NULL until chosen during onboarding (language picker / timezone flow).
    language: Mapped[str | None] = mapped_column(String(2), default=None)
    timezone: Mapped[str | None] = mapped_column(String(64), default=None)
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, default=lambda: datetime.datetime.now(datetime.timezone.utc)
    )


class Event(Base):
    __tablename__ = "events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.telegram_id", ondelete="CASCADE")
    )
    title: Mapped[str] = mapped_column(String(200))
    detail: Mapped[str] = mapped_column(String(500), default="")
    time_of_day: Mapped[str] = mapped_column(String(5))  # "HH:MM" user local
    recurrence: Mapped[str] = mapped_column(String(10), default="none")
    detail_weekday: Mapped[int | None] = mapped_column(Integer, default=None)  # weekly: 0=Mon
    detail_day: Mapped[int | None] = mapped_column(Integer, default=None)  # monthly: 1-31
    first_fire_utc: Mapped[datetime.datetime] = mapped_column(DateTime)
    source: Mapped[str] = mapped_column(String(10), default="manual")
    external_uid: Mapped[str | None] = mapped_column(String(200), default=None)
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, default=lambda: datetime.datetime.now(datetime.timezone.utc)
    )

    reminders: Mapped[list["Reminder"]] = relationship(
        cascade="all, delete-orphan", passive_deletes=True
    )
    occurrences: Mapped[list["Occurrence"]] = relationship(
        cascade="all, delete-orphan", passive_deletes=True
    )


class Reminder(Base):
    __tablename__ = "reminders"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    event_id: Mapped[int] = mapped_column(
        ForeignKey("events.id", ondelete="CASCADE")
    )
    offset_minutes: Mapped[int] = mapped_column(Integer)  # negative = before event
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, default=lambda: datetime.datetime.now(datetime.timezone.utc)
    )


class Occurrence(Base):
    __tablename__ = "occurrences"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    event_id: Mapped[int] = mapped_column(
        ForeignKey("events.id", ondelete="CASCADE")
    )
    fire_utc: Mapped[datetime.datetime] = mapped_column(DateTime, index=True)
    status: Mapped[str] = mapped_column(String(10), default="pending")
    is_override: Mapped[bool] = mapped_column(Boolean, default=False)
    is_cancelled: Mapped[bool] = mapped_column(Boolean, default=False)

    reminder_links: Mapped[list["OccurrenceReminder"]] = relationship(
        cascade="all, delete-orphan", passive_deletes=True
    )


class OccurrenceReminder(Base):
    __tablename__ = "occurrence_reminders"
    __table_args__ = (
        UniqueConstraint("occurrence_id", "reminder_id", name="uq_occ_rem"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    occurrence_id: Mapped[int] = mapped_column(
        ForeignKey("occurrences.id", ondelete="CASCADE")
    )
    reminder_id: Mapped[int] = mapped_column(
        ForeignKey("reminders.id", ondelete="CASCADE")
    )
    sent_at: Mapped[datetime.datetime | None] = mapped_column(DateTime, default=None)
    failed: Mapped[bool] = mapped_column(Boolean, default=False)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    last_error: Mapped[str | None] = mapped_column(String(300), default=None)


class EventSchedule(Base):
    """Service metadata kept separate so existing event schemas stay intact."""

    __tablename__ = "event_schedules"

    event_id: Mapped[int] = mapped_column(
        ForeignKey("events.id", ondelete="CASCADE"), primary_key=True
    )
    timezone: Mapped[str] = mapped_column(String(64))
    collected_through: Mapped[datetime.datetime | None] = mapped_column(
        DateTime, default=None
    )


class Notification(Base):
    """Durable reminder outbox; delivery is separate from acknowledgement."""

    __tablename__ = "notifications"
    __table_args__ = (
        UniqueConstraint("occurrence_id", "reminder_id", name="uq_notification_reminder"),
        # Old callback/delivery IDs must never refer to a replacement notification.
        {"sqlite_autoincrement": True},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.telegram_id", ondelete="CASCADE"), index=True
    )
    event_id: Mapped[int] = mapped_column(
        ForeignKey("events.id", ondelete="CASCADE"), index=True
    )
    occurrence_id: Mapped[int] = mapped_column(
        ForeignKey("occurrences.id", ondelete="CASCADE"), index=True
    )
    reminder_id: Mapped[int] = mapped_column(
        ForeignKey("reminders.id", ondelete="CASCADE")
    )
    due_at: Mapped[datetime.datetime] = mapped_column(DateTime, index=True)
    arrived_at: Mapped[datetime.datetime | None] = mapped_column(DateTime, default=None)
    acknowledged: Mapped[bool] = mapped_column(Boolean, default=False)
    snoozed_until: Mapped[datetime.datetime | None] = mapped_column(DateTime, default=None)
    delivered: Mapped[bool] = mapped_column(Boolean, default=False)
    # Compare-and-set token: a stale send cannot mark a newer snooze delivered.
    delivery_version: Mapped[int] = mapped_column(Integer, default=0)


class ChatState(Base):
    """Restart-safe Telegram message references; no framework dependencies."""

    __tablename__ = "chat_states"

    user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.telegram_id", ondelete="CASCADE"), primary_key=True
    )
    chat_id: Mapped[int] = mapped_column(BigInteger)
    main_message_id: Mapped[int | None] = mapped_column(BigInteger, default=None)
    notification_message_id: Mapped[int | None] = mapped_column(BigInteger, default=None)
    display_name: Mapped[str] = mapped_column(String(200), default="")


class GoogleCredential(Base):
    """Encrypted Google tokens, separate from imported schedule events."""

    __tablename__ = "google_credentials"

    user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.telegram_id", ondelete="CASCADE"), primary_key=True
    )
    generation: Mapped[str] = mapped_column(String(64))
    access_token: Mapped[str | None] = mapped_column(String, default=None)
    refresh_token: Mapped[str | None] = mapped_column(String, default=None)
    expires_at: Mapped[datetime.datetime | None] = mapped_column(DateTime, default=None)


class GoogleOAuthState(Base):
    """Only a SHA-256 digest of each short-lived, single-use OAuth state."""

    __tablename__ = "google_oauth_states"

    state_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.telegram_id", ondelete="CASCADE"), index=True
    )
    generation: Mapped[str] = mapped_column(String(64))
    expires_at: Mapped[datetime.datetime] = mapped_column(DateTime, index=True)


class GoogleCalendarSelection(Base):
    __tablename__ = "google_calendar_selections"

    user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.telegram_id", ondelete="CASCADE"), primary_key=True
    )
    calendar_id: Mapped[str] = mapped_column(String(1024), primary_key=True)
    summary: Mapped[str] = mapped_column(String(1024), default="")
    timezone: Mapped[str] = mapped_column(String(64), default="UTC")


class GoogleEventImport(Base):
    """Calendar membership for safe selected-calendar reconciliation."""
    __tablename__ = "google_event_imports"
    event_id: Mapped[int] = mapped_column(ForeignKey("events.id", ondelete="CASCADE"), primary_key=True)
    calendar_id: Mapped[str] = mapped_column(String(1024))
