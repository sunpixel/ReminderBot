"""English strings."""

STRINGS: dict[str, str] = {
    # onboarding
    "welcome": (
        "👋 Hi! I'm your personal schedule assistant.\n\n"
        "📅 I keep your events and reminders, and ⏰ ping you "
        "before each one — in your timezone, right on time."
    ),
    "pick_language": "🌍 Please choose your language:",
    "pick_timezone": (
        "🌐 Now pick your timezone — I use it to remind you at the "
        "right local time:"
    ),
    "timezone_saved": "✅ Timezone saved: {timezone}",
    "type_city_prompt": (
        "🏙️ Or type your city or region (for example: Madrid, Tokyo, "
        "Europe/Berlin):"
    ),
    "timezone_invalid": (
        "🤔 I couldn't find that timezone. Please type it again or pick "
        "one from the list below 👇"
    ),
    # main menu / wizard
    "menu_main": "🏠 Main menu. What would you like to do?",
    "menu_create_event": "➕ Create event",
    "menu_my_events": "📚 My events",
    "menu_settings": "⚙️ Settings",
    "event_title_prompt": (
        "📝 Great! What's the event about? Send me a short title "
        "(e.g. “Dentist”, “Party 🎉”):"
    ),
    "event_when_prompt": (
        "🗓️ When is it? Tell me in plain language — e.g. “tomorrow at "
        "18:30” or “25.12 at 10:00” — or pick on the calendar:"
    ),
    "parse_date_prompt": "📅 What date? Type it like 25.12 or 25.12.2026:",
    "parse_time_prompt": "⏰ What time? Type it like 18:30:",
    "parse_invalid": (
        "😕 I didn't understand that. Try rephrasing, e.g. “tomorrow at "
        "9:00” or “25.12 at 18:30”:"
    ),
    "pick_recurrence": "🔁 How often does this event happen?",
    "rec_none": "Once 🎯",
    "rec_daily": "Every day ☀️",
    "rec_weekly": "Every week 🔁",
    "rec_monthly": "Every month 🗓️",
    "pick_weekday": "📆 Which weekday does it repeat on?",
    "pick_month_day": "🔢 Which day of the month?",
    "pick_month": "📅 Which month?",
    "pick_reminder_count": (
        "🔔 How many reminders do you want for this event? (up to 3)"
    ),
    "pick_reminder_offset": (
        "⏰ When should reminder {n} fire relative to the event?"
    ),
    "reminders_max_note": "ℹ️ You can set up to 3 reminders per event.",
    "confirm_summary": "📋 Please confirm:\n\n{summary}",
    "confirm_save": "💾 Save event",
    "confirm_cancel": "🗑 Discard",
    "event_saved": "✅ Event saved! I'll remind you before each occurrence. 🎉",
    "past_time_error": "⛔ That time is in the past. Please pick a future date and time.",
    "next_valid_suggestion": "💡 Next valid time could be: {suggestion}",
    # events list
    "myevents_empty": "📭 You don't have any events yet. Create one from the main menu!",
    "myevents_list_header": "📚 Your events:",
    "event_detail": (
        "📌 {title}\n🗓 {when}\n🔁 {recurrence}\n🔔 {reminders}\n📝 {detail}"
    ),
    # buttons
    "btn_edit": "✏️ Edit",
    "btn_delete": "🗑 Delete",
    "btn_reminders": "🔔 Reminders",
    "btn_back": "⬅️ Back",
    "btn_cancel": "❌ Cancel",
    "btn_yes": "✅ Yes",
    "btn_no": "🚫 No",
    # edit/delete scope
    "edit_scope_question": (
        "🔧 What should I change — just this occurrence, this and all "
        "future ones, or the whole series?"
    ),
    "edit_scope_this": "📍 Just this one",
    "edit_scope_future": "🔮 This and all future",
    "edit_scope_all": "🔄 The whole series",
    "deleted_this": "✅ This occurrence was cancelled.",
    "deleted_future": "✅ All future occurrences were removed.",
    "deleted_all": "✅ Event and all its occurrences were deleted.",
    # settings
    "settings_title": "⚙️ Settings",
    "settings_language": "🌍 Language",
    "settings_timezone": "🌐 Timezone",
    # reminders
    "reminder_fired_at_time": (
        "⏰ Reminder: your event “{title}” starts at {time}!"
    ),
    "reminder_fired_before": (
        "⏰ Reminder: your event “{title}” is in {offset} minutes!"
    ),
    "delayed_note": (
        "😅 Sorry — this reminder arrived {minutes} min late because of "
        "a technical issue."
    ),
    "missed_digest_header": "📋 You missed these reminders while I was offline:",
    "digest_line": "• {title} — {time}",
    "blocked_notice": (
        "⚠️ Some reminders couldn't be delivered to Telegram earlier. "
        "Press /start if you want reminders again 😉"
    ),
    # errors
    "error_generic": "😵 Something went wrong. Please try again in a moment.",
    "rate_limit_wait": (
        "🐢 Slow down a little — please wait {seconds} seconds before "
        "trying again."
    ),
}