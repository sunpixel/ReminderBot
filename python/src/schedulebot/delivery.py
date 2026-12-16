"""Durable reminder polling and the separate, combined notification message."""

import asyncio
import logging
from datetime import datetime, timezone
from html import escape
from zoneinfo import ZoneInfo

from telegram.error import BadRequest, Forbidden, TelegramError

from . import service
from .interface import PAGE_SIZE, database_lock, delete_message, keyboard, user_lock, with_home
from .models import ChatState, User
from .ui_strings import ui

logger = logging.getLogger(__name__)
UTC = timezone.utc


async def refresh_notifications(app, session, state, user, *, page=0, fresh=False, now=None):
    """Caller holds the user's lock. New arrivals send; other actions edit silently."""
    pending = await service.list_pending(session, user.telegram_id, now or datetime.now(UTC))
    if not pending:
        if state.notification_message_id:
            await delete_message(app.bot, state.chat_id, state.notification_message_id)
            state.notification_message_id = None
            await session.commit()
        return
    if fresh and all(item.delivered for item in pending):
        return  # The user may have handled the due item since collection.
    # Each alert has independent actions: advance alerts cannot consume at-time alerts.
    items = pending
    pages = max(1, (len(items) + PAGE_SIZE - 1) // PAGE_SIZE)
    page = min(max(0, page), pages - 1)
    lang = user.language or "en"
    mention = f'<a href="tg://user?id={user.telegram_id}">{escape(state.display_name or str(user.telegram_id))}</a>'
    lines = [f'{mention}\n{ui(lang, "notifications")}']
    rows = []
    for number, item in enumerate(items[page * PAGE_SIZE:(page + 1) * PAGE_SIZE], start=page * PAGE_SIZE + 1):
        when = item.fire_utc.replace(tzinfo=UTC).astimezone(ZoneInfo(user.timezone or "UTC"))
        link = f'https://t.me/{app.bot.username}?start=event_{item.event_id}'
        lead = int((item.fire_utc - item.due_at).total_seconds() // 60)
        label = ui(lang, "at_time") if lead == 0 else ui(lang, "before", n=lead)
        lines.append(f'{number}. <a href="{link}">{escape(item.title[:80])}</a>\n{when:%d-%m-%Y %H:%M} · {label}')
        rows.append([(f'{number}. {ui(lang, "open_event")}', f"event:{item.event_id}")])
        rows.append([(ui(lang, "ack"), f"ack:{item.id}"), (ui(lang, "snooze"), f"snooze:{item.id}")])
    lines.append(ui(lang, "page", page=page + 1, pages=pages))
    nav = []
    if page:
        nav.append(("←", f"notices:{page - 1}"))
    if page + 1 < pages:
        nav.append(("→", f"notices:{page + 1}"))
    if nav:
        rows.append(nav)
    text, markup = "\n\n".join(lines), with_home(keyboard(rows), lang)
    if state.notification_message_id and not fresh:
        try:
            await app.bot.edit_message_text(text, chat_id=state.chat_id,
                                           message_id=state.notification_message_id,
                                           parse_mode="HTML", reply_markup=markup,
                                           link_preview_options={"is_disabled": True})
            return
        except BadRequest as exc:
            reason = str(exc).lower()
            if "message is not modified" in reason:
                return
            if not any(s in reason for s in ("message to edit not found", "message can't be edited", "message can not be edited")):
                raise
    if state.notification_message_id:
        await delete_message(app.bot, state.chat_id, state.notification_message_id)
        state.notification_message_id = None
        await session.commit()
    message = await app.bot.send_message(state.chat_id, text, reply_markup=markup, parse_mode="HTML",
                                         disable_notification=not fresh,
                                         link_preview_options={"is_disabled": True})
    state.notification_message_id = message.message_id
    await session.commit()
    if fresh:
        for item in pending:
            await service.mark_delivered(session, user.telegram_id, item.id, version=item.delivery_version)
        await session.commit()


async def delivery_tick(app, *, now=None):
    now = now or datetime.now(UTC)
    async with database_lock(app), app.bot_data["sessions"]() as session:
        due = await service.collect_due(session, now)
        await session.commit()
    for uid in dict.fromkeys(item.user_id for item in due):
        async with user_lock(app, uid):
            try:
                async with database_lock(app), app.bot_data["sessions"]() as session:
                    state = await session.get(ChatState, uid)
                    user = await session.get(User, uid)
                    if state is not None and user is not None:
                        await refresh_notifications(app, session, state, user, fresh=True, now=now)
            except Forbidden:
                # Keep delivery pending; a later /start can restore access.
                logger.warning("Reminder delivery unavailable: bot blocked or chat inaccessible")
            except TelegramError:
                # Avoid including exception text: request URLs may contain the token.
                logger.warning("Telegram reminder delivery failed; will retry")


async def delivery_loop(app):
    interval = max(1, app.bot_data["settings"].poll_interval_seconds)
    while True:
        try:
            await delivery_tick(app)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Reminder scheduling failed; will retry")
        await asyncio.sleep(interval)
