"""Single-message, private-chat inline interface and event creation wizard."""

import asyncio
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy.ext.asyncio import AsyncSession
from telegram import InlineKeyboardButton as Button, InlineKeyboardMarkup as Markup, ReplyKeyboardRemove, Update
from telegram.error import BadRequest, Forbidden
from telegram.ext import ContextTypes

from . import service
from .i18n import SUPPORTED_LANGUAGES, t
from .keyboards import language_picker, timezone_shortlist
from .models import ChatState, User
from .parser import parse_event_input
from .timezone import resolve_city
from .ui_strings import ui

UTC = timezone.utc
PAGE_SIZE = 12


def database_lock(app):
    # SQLite has one writer; serialize UI and scheduler transactions.
    return app.bot_data.setdefault("database_lock", asyncio.Lock())


def user_lock(app, uid):
    return app.bot_data.setdefault("ui_locks", {}).setdefault(uid, asyncio.Lock())


def keyboard(rows):
    return Markup([[Button(label, callback_data=data) for label, data in row] for row in rows])


def with_home(markup, lang):
    """Give every screen the same escape route, without duplicate home actions."""
    rows = [[button for button in row if button.callback_data != "home"]
            for row in markup.inline_keyboard]
    rows = [row for row in rows if row]
    rows.append([Button(ui(lang, "home"), callback_data="home")])
    return Markup(rows)


def back(lang, target="home"):
    return [(t(lang, "btn_back"), target)]


def main_keyboard(lang):
    return keyboard([
        [(t(lang, "menu_create_event"), "create"), (t(lang, "menu_my_events"), "events:0")],
        [(t(lang, "menu_settings"), "settings")],
    ])


async def delete_message(bot, chat_id, message_id):
    """Only suppress an already absent message; other errors must not create duplicates."""
    try:
        await bot.delete_message(chat_id, message_id)
    except BadRequest as exc:
        if "message to delete not found" not in str(exc).lower():
            raise


async def render(bot, session, state, text, markup):
    """Edit the tracked interface, replacing only when Telegram disallows editing."""
    user = await session.get(User, state.user_id)
    markup = with_home(markup, (user.language if user else None) or "en")
    if state.main_message_id:
        try:
            await bot.edit_message_text(text, chat_id=state.chat_id,
                                        message_id=state.main_message_id, reply_markup=markup)
            return
        except BadRequest as exc:
            reason = str(exc).lower()
            if "message is not modified" in reason:
                return
            if not any(s in reason for s in ("message to edit not found", "message can't be edited", "message can not be edited")):
                raise
            await delete_message(bot, state.chat_id, state.main_message_id)
            state.main_message_id = None
            await session.commit()
    message = await bot.send_message(state.chat_id, text, reply_markup=markup)
    state.main_message_id = message.message_id
    await session.commit()


async def show_home(bot, session, state, user, note=""):
    lang = user.language or "en"
    await render(bot, session, state, (note + "\n\n" if note else "") + t(lang, "menu_main"), main_keyboard(lang))


async def show_settings(bot, session, state, user):
    lang = user.language or "en"
    text = f'{t(lang, "settings_title")}\n\n{t(lang, "settings_language")}: {SUPPORTED_LANGUAGES.get(lang, lang)}\n{t(lang, "settings_timezone")}: {user.timezone or "—"}'
    await render(bot, session, state, text, keyboard([
        [(t(lang, "settings_language"), "open:lang"), (t(lang, "settings_timezone"), "open:tz")], back(lang),
    ]))


async def show_zones(bot, session, state, user):
    lang = user.language or "en"
    rows = list(timezone_shortlist().inline_keyboard)
    rows.append([Button(t(lang, "btn_back"), callback_data="settings" if user.timezone else "home")])
    await render(bot, session, state, t(lang, "pick_timezone"), Markup(rows))


async def show_events(bot, session, state, user, page=0):
    lang = user.language or "en"
    total = await service.count_events(session, user.telegram_id)
    pages = max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE)
    page = min(max(0, page), pages - 1)
    events = await service.list_events(session, user.telegram_id, offset=page * PAGE_SIZE, limit=PAGE_SIZE)
    rows = []
    lines = [t(lang, "myevents_list_header") if events else t(lang, "myevents_empty")]
    for item in events:
        when = item.next_fire_utc.replace(tzinfo=UTC).astimezone(ZoneInfo(item.timezone))
        label = f'{when:%Y-%m-%d %H:%M} · {item.title[:60]}'
        rows.append([(label, f"event:{item.id}")])
    lines.append(ui(lang, "page", page=page + 1, pages=pages))
    nav = []
    if page:
        nav.append(("←", f"events:{page - 1}"))
    if page + 1 < pages:
        nav.append(("→", f"events:{page + 1}"))
    if nav:
        rows.append(nav)
    rows.append(back(lang))
    await render(bot, session, state, "\n\n".join(lines), keyboard(rows))


def event_summary(item, lang):
    return ui(lang, "summary", title=item.title, when=item.local_datetime.strftime("%Y-%m-%d %H:%M"),
              zone=item.timezone, repeat=t(lang, f"rec_{item.recurrence}"),
              lead=ui(lang, "before", n=item.reminder_minutes) if item.reminder_minutes else ui(lang, "at_time"))


async def show_event(bot, session, state, user, event_id):
    lang = user.language or "en"
    item = await service.get_event(session, user.telegram_id, event_id)
    if item is None:
        await show_home(bot, session, state, user, ui(lang, "not_found"))
        return
    # For recurring events show the upcoming occurrence rather than the original date.
    if item.next_fire_utc:
        when = item.next_fire_utc.replace(tzinfo=UTC).astimezone(ZoneInfo(item.timezone)).replace(tzinfo=None)
        from dataclasses import replace
        item = replace(item, local_datetime=when)
    await render(bot, session, state, event_summary(item, lang), keyboard([
        [(t(lang, "btn_edit"), f"edit:{event_id}"), (t(lang, "btn_delete"), f"delete:{event_id}")],
        back(lang, "events:0"),
    ]))


def parse_when(text, lang, zone):
    """Explicit dates first; then the existing offline EN/RU/ES parser."""
    for fmt in ("%Y-%m-%d %H:%M", "%d.%m.%Y %H:%M", "%d.%m %H:%M"):
        try:
            local = datetime.strptime(text.strip(), fmt)
            if fmt == "%d.%m %H:%M":
                local = local.replace(year=datetime.now(ZoneInfo(zone)).year)
            return local
        except ValueError:
            pass
    result = parse_event_input(text, lang, datetime.now(UTC), ZoneInfo(zone))
    return result.fire_local.replace(second=0, microsecond=0) if result.fire_local else None


def valid_local(local, zone):
    if local is None:
        return False
    aware = local.replace(tzinfo=ZoneInfo(zone), fold=0)
    return (aware.astimezone(UTC) > datetime.now(UTC)
            and aware.astimezone(UTC).astimezone(ZoneInfo(zone)).replace(tzinfo=None) == local)


async def wizard_screen(bot, session, state, user, wizard):
    lang = user.language or "en"
    step, data = wizard.step, wizard.data
    rows = []
    if step == "title":
        text = t(lang, "event_title_prompt")
    elif step == "description":
        text = ui(lang, "description")
    elif step == "when":
        text = ui(lang, "when")
        rows = [[("+10 min", "quick:10"), ("+1 h", "quick:60")]]
    elif step == "recurrence":
        text = t(lang, "pick_recurrence")
        rows = [[(t(lang, f"rec_{rec}"), f"rec:{rec}")] for rec in ("none", "daily", "weekly", "monthly")]
    elif step == "reminder":
        text = ui(lang, "reminder")
        rows = [[(ui(lang, "at_time") if n == 0 else ui(lang, "before", n=n), f"lead:{n}")]
                for n in (0, 10, 30, 60, 1440)]
    elif step == "confirm":
        text = ui(lang, "summary", title=data["title"], when=data["local_datetime"].strftime("%Y-%m-%d %H:%M"),
                  zone=user.timezone, repeat=t(lang, f'rec_{data["recurrence"]}'),
                  lead=ui(lang, "before", n=data["reminder_minutes"]) if data["reminder_minutes"] else ui(lang, "at_time"))
        if data.get("event_id"):
            text = ui(lang, "edit_note") + "\n\n" + text
        rows = [[(t(lang, "confirm_save"), "save")]]
    else:
        return
    rows.append([(t(lang, "btn_cancel"), "home")])
    await render(bot, session, state, text, keyboard(rows))


async def handle_update(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """One dispatcher so commands, callbacks and typed wizard input share state."""
    if not update.effective_user or not update.effective_chat or update.effective_chat.type != "private":
        if update.callback_query:
            await update.callback_query.answer()
        return
    if update.callback_query:
        await update.callback_query.answer()
    uid = update.effective_user.id
    async with user_lock(context.application, uid), database_lock(context.application):
        async with context.bot_data["sessions"]() as session:
            user = await session.get(User, uid)
            if user is None:
                user = User(telegram_id=uid)
                session.add(user)
                await session.flush()
            state = await session.get(ChatState, uid)
            if state is None:
                state = ChatState(user_id=uid, chat_id=update.effective_chat.id,
                                  display_name=update.effective_user.full_name)
                session.add(state)
            else:
                state.chat_id = update.effective_chat.id
                state.display_name = update.effective_user.full_name
            await session.commit()
            wizards = context.bot_data["wizards"]
            wizards.expire_stale(datetime.now(UTC))
            try:
                # Remove the old reply keyboard without leaving an extra bot message.
                if update.message and (update.message.text or "").split(" ")[0] == "/start":
                    removal = await context.bot.send_message(state.chat_id, "…", reply_markup=ReplyKeyboardRemove(), disable_notification=True)
                    await delete_message(context.bot, state.chat_id, removal.message_id)
                await route(update, context, session, state, user, wizards)
                await session.commit()
            finally:
                if update.message:
                    try:
                        await delete_message(context.bot, state.chat_id, update.message.message_id)
                    except (BadRequest, Forbidden):
                        # Telegram can refuse deletions (e.g. messages older than 48h).
                        import logging
                        logging.getLogger(__name__).warning("Telegram refused deletion of a processed input message")


async def route(update, context, session: AsyncSession, state, user, wizards):
    bot, uid, lang = context.bot, user.telegram_id, user.language or "en"
    text = update.message.text.strip() if update.message and update.message.text else ""
    action = update.callback_query.data if update.callback_query else None
    command = None
    if text.startswith("/"):
        command = text.split()[0].split("@")[0]
        action = {"/start": "home", "/cancel": "home", "/settings": "settings", "/timezone": "open:tz",
                  "/events": "events:0", "/create": "create"}.get(command, "home")
        if command == "/start" and len(text.split()) > 1 and text.split()[1].startswith("event_"):
            action = "event:" + text.split()[1][6:]
    else:
        for code in SUPPORTED_LANGUAGES:
            for key, target in (("menu_create_event", "create"), ("menu_my_events", "events:0"), ("menu_settings", "settings"), ("btn_cancel", "home")):
                if text == t(code, key):
                    action = target
    if action == "home":
        wizards.cancel(uid)
        # Home must work even during incomplete onboarding; /start still resumes it.
        if command != "/start":
            await show_home(bot, session, state, user)
            return
    if action and action.startswith("lang:"):
        code = action[5:]
        if code not in SUPPORTED_LANGUAGES:
            return
        user.language = lang = code
        wizards.cancel(uid)
        await session.commit()
        if user.timezone:
            await show_settings(bot, session, state, user)
        else:
            await show_zones(bot, session, state, user)
        return
    if action and action.startswith("tz:"):
        value = action[3:]
        wizards.cancel(uid)
        if value == "pick":
            wizards.start(uid, "timezone", {"fails": 0})
            wizards.update(uid, step="awaiting_city")
            await render(bot, session, state, t(lang, "type_city_prompt"), keyboard([back(lang, "open:tz")]))
            return
        try:
            ZoneInfo(value)
        except (KeyError, ValueError):
            await render(bot, session, state, t(lang, "timezone_invalid"), timezone_shortlist())
            return
        user.timezone = value
        await session.commit()
        await show_settings(bot, session, state, user)
        return
    if action == "open:lang" or (not user.language and action not in ("settings", "open:tz")):
        wizards.cancel(uid)
        await render(bot, session, state, t(lang, "pick_language"), language_picker())
        return
    if action == "open:tz":
        wizards.cancel(uid)
        await show_zones(bot, session, state, user)
        return
    if action == "settings":
        wizards.cancel(uid)
        await show_settings(bot, session, state, user)
        return
    if not user.timezone:
        st = wizards.get(uid)
        if not action and st and st.kind == "timezone":
            zone = resolve_city(text)
            if zone:
                user.timezone = zone
                wizards.cancel(uid)
                await session.commit()
                await show_settings(bot, session, state, user)
            else:
                await render(bot, session, state, t(lang, "timezone_invalid"), timezone_shortlist())
            return
        await show_zones(bot, session, state, user)
        return
    st = wizards.get(uid)
    if not action and st and st.kind == "timezone":
        zone = resolve_city(text)
        if zone:
            user.timezone = zone
            wizards.cancel(uid)
            await session.commit()
            await show_settings(bot, session, state, user)
        else:
            await render(bot, session, state, t(lang, "timezone_invalid"), timezone_shortlist())
        return
    if action == "home":
        wizards.cancel(uid)
        await show_home(bot, session, state, user)
    elif action and action.startswith("events:"):
        wizards.cancel(uid)
        try:
            page = int(action.split(":")[1])
        except ValueError:
            return
        await show_events(bot, session, state, user, page)
    elif action and action.split(":")[0] in ("event", "edit", "delete", "destroy", "ack", "snooze", "notices"):
        kind, _, value = action.partition(":")
        try:
            ident = int(value)
        except ValueError:
            return
        if kind in ("ack", "snooze", "notices"):
            from .delivery import refresh_notifications
            if kind == "ack":
                await service.acknowledge(session, uid, ident)
            elif kind == "snooze":
                await service.snooze(session, uid, ident, datetime.now(UTC))
            await session.commit()
            await refresh_notifications(context.application, session, state, user,
                                        page=ident if kind == "notices" else 0, fresh=False)
            return
        wizards.cancel(uid)
        item = await service.get_event(session, uid, ident)
        if not item:
            await show_home(bot, session, state, user, ui(lang, "not_found"))
        elif kind == "event":
            await show_event(bot, session, state, user, ident)
        elif kind == "delete":
            await render(bot, session, state, ui(lang, "delete_confirm"), keyboard([
                [(t(lang, "btn_yes"), f"destroy:{ident}")], back(lang, f"event:{ident}"),
            ]))
        elif kind == "destroy":
            await service.delete_event(session, uid, ident)
            await session.commit()
            from .delivery import refresh_notifications
            await refresh_notifications(context.application, session, state, user, fresh=False)
            await show_events(bot, session, state, user)
        elif kind == "edit":
            wizards.start(uid, "event", {"event_id": ident, "title": item.title})
            wizards.update(uid, step="title")
            await wizard_screen(bot, session, state, user, wizards.get(uid))
    elif action == "create":
        wizards.cancel(uid)
        await render(bot, session, state, ui(lang, "create_mode"), keyboard([
            [(ui(lang, "guided"), "mode:guided"), (ui(lang, "free_text"), "mode:text")], back(lang),
        ]))
    elif action in ("mode:guided", "mode:text"):
        wizards.start(uid, "event")
        wizards.update(uid, step="title" if action == "mode:guided" else "description")
        await wizard_screen(bot, session, state, user, wizards.get(uid))
    elif action and (action.startswith(("quick:", "rec:", "lead:")) or action == "save"):
        if not st or st.kind != "event":
            await show_home(bot, session, state, user, ui(lang, "expired"))
            return
        if action.startswith("quick:") and st.step == "when":
            if action not in ("quick:10", "quick:60"):
                return
            local = (datetime.now(UTC) + timedelta(minutes=int(action[6:]))).astimezone(ZoneInfo(user.timezone)).replace(tzinfo=None, second=0, microsecond=0)
            wizards.update(uid, local_datetime=local, step="recurrence")
        elif action.startswith("rec:") and st.step == "recurrence":
            if action[4:] not in ("none", "daily", "weekly", "monthly"):
                return
            wizards.update(uid, recurrence=action[4:], step="reminder")
        elif action.startswith("lead:") and st.step == "reminder":
            if action[5:] not in ("0", "10", "30", "60", "1440"):
                return
            wizards.update(uid, reminder_minutes=int(action[5:]), step="confirm")
        elif action == "save" and st.step == "confirm":
            if not valid_local(st.data["local_datetime"], user.timezone):
                wizards.update(uid, step="when")
                await render(bot, session, state, ui(lang, "invalid_when"), keyboard([back(lang)]))
                return
            data = dict(st.data)
            event_id = data.pop("event_id", None)
            if event_id:
                saved = await service.update_event(session, uid, event_id, timezone=user.timezone, **data)
                if saved is None:
                    wizards.cancel(uid)
                    await show_home(bot, session, state, user, ui(lang, "not_found"))
                    return
            else:
                saved = await service.create_event(session, uid, timezone=user.timezone, **data)
            await session.commit()
            wizards.cancel(uid)
            from .delivery import refresh_notifications
            await refresh_notifications(context.application, session, state, user, fresh=False)
            await show_event(bot, session, state, user, saved.id)
            return
        await wizard_screen(bot, session, state, user, st)
    elif not action and text:
        if not st:
            wizards.start(uid, "event")
            wizards.update(uid, step="description")
            st = wizards.get(uid)
        if st.kind != "event":
            return
        if st.step == "title":
            if not 1 <= len(text) <= 200:
                await render(bot, session, state, ui(lang, "title_invalid"), keyboard([back(lang)]))
                return
            wizards.update(uid, title=text, step="when")
        elif st.step == "description":
            parsed = parse_event_input(text, lang, datetime.now(UTC), ZoneInfo(user.timezone))
            title = parsed.title
            if not title or len(title) > 200:
                await render(bot, session, state, ui(lang, "title_invalid"), keyboard([back(lang)]))
                return
            wizards.update(uid, title=title)
            local = parsed.fire_local.replace(second=0, microsecond=0) if parsed.fire_local else None
            if valid_local(local, user.timezone):
                wizards.update(uid, local_datetime=local, step="recurrence")
            else:
                wizards.update(uid, step="when")
        elif st.step == "when":
            local = parse_when(text, lang, user.timezone)
            if not valid_local(local, user.timezone):
                await render(bot, session, state, ui(lang, "invalid_when") + "\n\n" + ui(lang, "when"), keyboard([back(lang)]))
                return
            wizards.update(uid, local_datetime=local, step="recurrence")
        await wizard_screen(bot, session, state, user, st)
