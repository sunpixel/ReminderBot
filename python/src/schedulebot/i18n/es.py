"""Cadena de texto en español."""

STRINGS: dict[str, str] = {
    # onboarding
    "welcome": (
        "👋 ¡Hola! Soy tu asistente personal de agenda.\n\n"
        "📅 Guardo tus eventos y recordatorios, y ⏰ te aviso antes de cada "
        "uno — en tu zona horaria, puntual."
    ),
    "pick_language": "🌍 Por favor, elige tu idioma:",
    "pick_timezone": (
        "🌐 Ahora elige tu zona horaria — la uso para avisarte a la hora "
        "local correcta:"
    ),
    "timezone_saved": "✅ Zona horaria guardada: {timezone}",
    "type_city_prompt": (
        "🏙️ O escribe tu ciudad o región (por ejemplo: Madrid, Tokio, "
        "Europe/Berlin):"
    ),
    "timezone_invalid": (
        "🤔 No encontré esa zona horaria. Escríbela de nuevo o elige una de "
        "la lista de abajo 👇"
    ),
    # menú principal / asistente
    "menu_main": "🏠 Menú principal. ¿Qué quieres hacer?",
    "menu_create_event": "➕ Crear evento",
    "menu_my_events": "📚 Mis eventos",
    "menu_settings": "⚙️ Ajustes",
    "event_title_prompt": (
        "📝 ¡Genial! ¿De qué es el evento? Envíame un título corto "
        "(p. ej. «Dentista», «Fiesta 🎉»):"
    ),
    "event_when_prompt": (
        "🗓️ ¿Cuándo es? Dímelo con tus palabras — p. ej. «mañana a las "
        "18:30» o «25.12 a las 10:00» — o elige en el calendario:"
    ),
    "parse_date_prompt": "📅 ¿Qué fecha? Escríbela como 25.12 o 25.12.2026:",
    "parse_time_prompt": "⏰ ¿A qué hora? Escríbela como 18:30:",
    "parse_invalid": (
        "😕 No lo entendí. Prueba a reformularlo, p. ej. «mañana a las "
        "9:00» o «25.12 a las 18:30»:"
    ),
    "pick_recurrence": "🔁 ¿Con qué frecuencia se repite este evento?",
    "rec_none": "Una vez 🎯",
    "rec_daily": "Todos los días ☀️",
    "rec_weekly": "Cada semana 🔁",
    "rec_monthly": "Cada mes 🗓️",
    "pick_weekday": "📆 ¿Qué día de la semana se repite?",
    "pick_month_day": "🔢 ¿Qué día del mes?",
    "pick_month": "📅 ¿Qué mes?",
    "pick_reminder_count": (
        "🔔 ¿Cuántos recordatorios quieres para este evento? (máximo 3)"
    ),
    "pick_reminder_offset": "⏰ ¿Cuándo debe sonar el recordatorio n.º {n} respecto al evento?",
    "reminders_max_note": "ℹ️ Puedes configurar hasta 3 recordatorios por evento.",
    "confirm_summary": "📋 Confirma, por favor:\n\n{summary}",
    "confirm_save": "💾 Guardar evento",
    "confirm_cancel": "🗑 Descartar",
    "event_saved": "✅ ¡Evento guardado! Te avisaré antes de cada ocurrencia. 🎉",
    "past_time_error": (
        "⛔ Esa hora ya pasó. Elige una fecha y hora futuras, por favor."
    ),
    "next_valid_suggestion": "💡 El próximo momento válido podría ser: {suggestion}",
    # lista de eventos
    "myevents_empty": "📭 Aún no tienes eventos. ¡Crea uno desde el menú principal!",
    "myevents_list_header": "📚 Tus eventos:",
    "event_detail": (
        "📌 {title}\n🗓 {when}\n🔁 {recurrence}\n🔔 {reminders}\n📝 {detail}"
    ),
    # botones
    "btn_edit": "✏️ Editar",
    "btn_delete": "🗑 Borrar",
    "btn_reminders": "🔔 Recordatorios",
    "btn_back": "⬅️ Atrás",
    "btn_cancel": "❌ Cancelar",
    "btn_yes": "✅ Sí",
    "btn_no": "🚫 No",
    # editar/borrar
    "edit_scope_question": (
        "🔧 ¿Qué debo cambiar — solo esta ocurrencia, esta y todas las "
        "futuras, o toda la serie?"
    ),
    "edit_scope_this": "📍 Solo esta",
    "edit_scope_future": "🔮 Esta y todas las futuras",
    "edit_scope_all": "🔄 Toda la serie",
    "deleted_this": "✅ Se canceló esta ocurrencia.",
    "deleted_future": "✅ Se eliminaron todas las ocurrencias futuras.",
    "deleted_all": "✅ Evento y todas sus ocurrencias eliminados.",
    # ajustes
    "settings_title": "⚙️ Ajustes",
    "settings_language": "🌍 Idioma",
    "settings_timezone": "🌐 Zona horaria",
    # recordatorios
    "reminder_fired_at_time": "⏰ Recordatorio: ¡tu evento «{title}» empieza a las {time}!",
    "reminder_fired_before": "⏰ Recordatorio: tu evento «{title}» es en {offset} minutos!",
    "delayed_note": (
        "😅 Perdona — este recordatorio llegó con {minutes} min de retraso "
        "por un problema técnico."
    ),
    "missed_digest_header": (
        "📋 Te perdiste estos recordatorios mientras estaba desconectado:"
    ),
    "digest_line": "• {title} — {time}",
    "blocked_notice": (
        "⚠️ Algunos recordatorios no pudieron entregarse en Telegram antes. "
        "Pulsa /start si quieres volver a recibirlos 😉"
    ),
    # errores
    "error_generic": "😵 Algo salió mal. Inténtalo de nuevo en un momento.",
    "rate_limit_wait": (
        "🐢 Con calma — espera {seconds} segundos antes de intentarlo de "
        "nuevo."
    ),
}