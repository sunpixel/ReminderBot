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
        [(t(lang, "settings_language"), "open:lang"), (t(lang, "settings_timezone"), "open:tz")], [(ui(lang, "calendars"), "calendars")], back(lang),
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
        label = f'{item.title[:60]} | {when:%d-%m-%Y %H:%M}'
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
    return ui(lang, "summary", title=item.title, when=item.local_datetime.strftime("%d-%m-%Y %H:%M"),
              zone=item.timezone, repeat=t(lang, f"rec_{item.recurrence}"),
              lead=reminder_summary(lang, tuple(-o for o in item.reminder_offsets if o < 0))) + "\n\n" + ui(lang, "notes_label") + ":\n" + (item.detail or "—")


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
    for fmt in ("%d-%m-%Y %H:%M", "%Y-%m-%d %H:%M", "%d.%m.%Y %H:%M", "%d.%m %H:%M"):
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
    elif step == "notes":
        text = ui(lang, "notes")
        rows = [[(ui(lang, "clear" if data.get("field") else "skip"), "notes:skip")]]
    elif step == "zone":
        text = ui(lang, "zone_prompt")
    elif step == "custom_reminder":
        text = ui(lang, "custom_prompt")
    elif step == "when":
        text = ui(lang, "when")
        rows = [[("+10 min", "quick:10"), ("+1 h", "quick:60")]]
    elif step == "recurrence":
        text = t(lang, "pick_recurrence")
        rows = [[(t(lang, f"rec_{rec}"), f"rec:{rec}")] for rec in ("none", "daily", "weekly", "monthly")]
    elif step == "reminder":
        text = ui(lang, "reminder_policy")
        rows = [[(ui(lang, "before", n=n), f"lead:{n}")] for n in (10, 30, 60, 1440)]
        rows.append([(ui(lang, "custom"), "lead:custom")])
    elif step == "confirm":
        text = ui(lang, "summary", title=data["title"], when=data["local_datetime"].strftime("%d-%m-%Y %H:%M"),
                  zone=data.get("timezone", user.timezone), repeat=t(lang, f'rec_{data["recurrence"]}'),
                  lead=reminder_summary(lang, data.get("advance_minutes", (10,))))
        text += "\n\n" + ui(lang, "notes_label") + ":\n" + (data.get("detail") or "—")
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
            await show_editor(bot, session, state, user, item)
    elif action and action.startswith("field:"):
        await start_field_edit(bot, session, state, user, wizards, action)
    elif action == "calendars" or (action and action.startswith("google:")):
        wizards.cancel(uid)
        await calendar_action(context.application, session, state, user, action)
    elif action == "create":
        wizards.cancel(uid)
        await render(bot, session, state, ui(lang, "create_mode"), keyboard([
            [(ui(lang, "guided"), "mode:guided"), (ui(lang, "free_text"), "mode:text")], back(lang),
        ]))
    elif action in ("mode:guided", "mode:text"):
        wizards.start(uid, "event", {"timezone": user.timezone, "detail": ""})
        wizards.update(uid, step="title" if action == "mode:guided" else "description")
        await wizard_screen(bot, session, state, user, wizards.get(uid))
    elif action and (action.startswith(("quick:", "rec:", "lead:", "notes:")) or action == "save"):
        if not st or st.kind != "event":
            await show_home(bot, session, state, user, ui(lang, "expired"))
            return
        if action == "notes:skip" and st.step == "notes":
            wizards.update(uid, detail="", step="confirm" if st.data.get("field") else "when")
        elif action == "lead:custom" and st.step == "reminder":
            wizards.update(uid, step="custom_reminder")
        elif action.startswith("quick:") and st.step == "when":
            if action not in ("quick:10", "quick:60"):
                return
            local = (datetime.now(UTC) + timedelta(minutes=int(action[6:]))).astimezone(ZoneInfo(st.data.get("timezone", user.timezone))).replace(tzinfo=None, second=0, microsecond=0)
            wizards.update(uid, local_datetime=local, step="confirm" if st.data.get("field") else "recurrence")
        elif action.startswith("rec:") and st.step == "recurrence":
            if action[4:] not in ("none", "daily", "weekly", "monthly"):
                return
            wizards.update(uid, recurrence=action[4:], step="confirm" if st.data.get("field") else "reminder")
        elif action.startswith("lead:") and st.step == "reminder":
            if action[5:] not in ("0", "10", "30", "60", "1440"):
                return
            wizards.update(uid, advance_minutes=(int(action[5:]) or 10,), step="confirm")
        elif action == "save" and st.step == "confirm":
            data = dict(st.data)
            event_id = data.pop("event_id", None)
            field = data.pop("field", None)
            zone = data.get("timezone", user.timezone)
            if (not field or field in ("when", "zone")) and not valid_local(data["local_datetime"], zone):
                wizards.update(uid, step="when")
                await render(bot, session, state, ui(lang, "invalid_when"), keyboard([back(lang)]))
                return
            if event_id:
                keys = {"title": ("title",), "notes": ("detail",), "when": ("local_datetime",),
                        "zone": ("timezone",), "recurrence": ("recurrence",), "reminder": ("advance_minutes",)}[field]
                saved = await service.patch_event(session, uid, event_id, **{key: data[key] for key in keys})
                if saved is None:
                    wizards.cancel(uid)
                    await show_home(bot, session, state, user, ui(lang, "not_found"))
                    return
            else:
                saved = await service.create_event(session, uid, **data)
            await session.commit()
            wizards.cancel(uid)
            from .delivery import refresh_notifications
            await refresh_notifications(context.application, session, state, user, fresh=False)
            await show_event(bot, session, state, user, saved.id)
            return
        await wizard_screen(bot, session, state, user, st)
    elif not action and text:
        if not st:
            wizards.start(uid, "event", {"timezone": user.timezone, "detail": ""})
            wizards.update(uid, step="description")
            st = wizards.get(uid)
        if st.kind != "event":
            return
        if st.step == "title":
            if not 1 <= len(text) <= 200:
                await render(bot, session, state, ui(lang, "title_invalid"), keyboard([back(lang)]))
                return
            wizards.update(uid, title=text, step="confirm" if st.data.get("field") else "notes")
        elif st.step == "notes":
            if len(text) > 2500:
                await render(bot, session, state, ui(lang, "notes_invalid"), keyboard([back(lang)]))
                return
            wizards.update(uid, detail=text, step="confirm" if st.data.get("field") else "when")
        elif st.step == "zone":
            try:
                ZoneInfo(text)
            except (KeyError, ValueError):
                await render(bot, session, state, ui(lang, "zone_prompt"), keyboard([back(lang)]))
                return
            wizards.update(uid, timezone=text, step="confirm")
        elif st.step == "custom_reminder":
            try:
                advances = tuple(int(n.strip()) for n in text.split(","))
                advances = service._advances(advances)
            except ValueError:
                await render(bot, session, state, ui(lang, "custom_prompt"), keyboard([back(lang)]))
                return
            wizards.update(uid, advance_minutes=advances, step="confirm")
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
            local = parse_when(text, lang, st.data.get("timezone", user.timezone))
            if not valid_local(local, st.data.get("timezone", user.timezone)):
                await render(bot, session, state, ui(lang, "invalid_when") + "\n\n" + ui(lang, "when"), keyboard([back(lang)]))
                return
            wizards.update(uid, local_datetime=local, step="confirm" if st.data.get("field") else "recurrence")
        await wizard_screen(bot, session, state, user, st)


def reminder_summary(lang, advances):
    return " + ".join([ui(lang, "at_time"), *[ui(lang, "before", n=n) for n in advances]])


async def show_editor(bot, session, state, user, item):
    lang = user.language or "en"
    fields = ("reminder",) if item.source == "google" else ("title", "notes", "when", "zone", "recurrence", "reminder")
    labels = {"notes": "notes_label", **{name: "field_" + name for name in fields if name != "notes"}}
    text = ui(lang, "google_owned") if item.source == "google" else ui(lang, "edit_fields")
    await render(bot, session, state, text, keyboard([
        [(ui(lang, labels[name]), f"field:{item.id}:{name}")] for name in fields
    ] + [back(lang, f"event:{item.id}")]))


async def start_field_edit(bot, session, state, user, wizards, action):
    parts = action.split(":")
    if len(parts) != 3 or not parts[1].isdigit():
        return
    field = parts[2]
    if field not in ("title", "notes", "when", "zone", "recurrence", "reminder"):
        return
    item = await service.get_event(session, user.telegram_id, int(parts[1]))
    if item is None:
        await show_home(bot, session, state, user, ui(user.language or "en", "not_found"))
        return
    if item.source == "google" and field != "reminder":
        await show_editor(bot, session, state, user, item)
        return
    wizards.start(user.telegram_id, "event", dict(event_id=item.id, field=field, title=item.title,
        detail=item.detail, local_datetime=item.local_datetime, timezone=item.timezone, recurrence=item.recurrence,
        advance_minutes=tuple(-o for o in item.reminder_offsets if o < 0) or (10,)))
    wizards.update(user.telegram_id, step=field)
    await wizard_screen(bot, session, state, user, wizards.get(user.telegram_id))


async def calendar_action(app, session, state, user, action):
    from .google_calendar import CalendarError
    from .models import GoogleCredential
    from .calendar_sync import reconcile_snapshot
    lang, uid = user.language or "en", user.telegram_id
    integration = app.bot_data["calendars"]
    if not integration.enabled:
        await render(app.bot, session, state, ui(lang, "google_disabled"), keyboard([back(lang, "settings")]))
        return
    try:
        await session.commit()
        if action == "google:connect":
            url = await integration.connect_url(uid)
            markup = Markup([[Button(ui(lang, "connect_google"), url=url)],
                             [Button(ui(lang, "calendars"), callback_data="calendars")]])
            await render(app.bot, session, state, ui(lang, "google_connect"), markup)
            return
        if action == "google:disconnect":
            await render(app.bot, session, state, ui(lang, "disconnect_confirm"), keyboard([
                [(t(lang, "btn_yes"), "google:confirm_disconnect")], back(lang, "calendars")]))
            return
        if action == "google:confirm_disconnect":
            await integration.disconnect(uid)
            await render(app.bot, session, state, ui(lang, "disconnected"), keyboard([back(lang, "settings")]))
            return
        credential = await session.get(GoogleCredential, uid)
        await session.commit()
        if credential is None or not credential.refresh_token:
            await render(app.bot, session, state, ui(lang, "calendars"), keyboard([
                [(ui(lang, "connect_google"), "google:connect")], back(lang, "settings")]))
            return
        if action == "google:sync":
            snapshot = await integration.snapshot(uid)
            await reconcile_snapshot(session, uid, snapshot)
            await session.commit()
            from .delivery import refresh_notifications
            await refresh_notifications(app, session, state, user)
        calendars = await integration.calendars(uid)
        if action.startswith("google:toggle:"):
            index = action.split(":")[-1]
            # The ID mapping belongs to the displayed screen, not a newly fetched
            # list whose ordering can change between the click and request.
            mapping = app.bot_data.setdefault("calendar_choices", {}).get(uid, {})
            calendar_id = mapping.get(index)
            target = next((c for c in calendars if c.id == calendar_id), None)
            if target is not None:
                await integration.select_calendar(uid, target.id, not target.selected)
                calendars = await integration.calendars(uid)
        page_text = ui(lang, "synced") + "\n\n" if action == "google:sync" else ""
        rows, mapping = [], {}
        for index, calendar in enumerate(calendars):
            mapping[str(index)] = calendar.id
            rows.append([(("✓ " if calendar.selected else "○ ") + calendar.summary[:60], f"google:toggle:{index}")])
        app.bot_data.setdefault("calendar_choices", {})[uid] = mapping
        rows += [[(ui(lang, "sync_now"), "google:sync")],
                 [(ui(lang, "disconnect_google"), "google:disconnect")], back(lang, "settings")]
        await render(app.bot, session, state, page_text + ui(lang, "calendar_select"), keyboard(rows))
    except CalendarError:
        await session.rollback()
        await render(app.bot, session, state, ui(lang, "google_error"), keyboard([
            [(ui(lang, "connect_google"), "google:connect")], back(lang, "settings")]))
