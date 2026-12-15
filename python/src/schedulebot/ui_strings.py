"""Strings for the inline event interface (EN/RU/ES)."""

_STRINGS = {
    "en": {
        "create_mode": "Create an event: choose guided setup, or send a description such as ‘Dentist tomorrow at 15:00’.",
        "guided": "Step by step", "free_text": "Write a description",
        "description": "Send an event description, e.g. Dentist tomorrow at 15:00.",
        "when": "When? Send YYYY-MM-DD HH:MM, DD.MM.YYYY HH:MM, or e.g. tomorrow at 15:00 (your timezone).",
        "title_invalid": "Please use a title between 1 and 200 characters.",
        "invalid_when": "Please enter a future date and time. For daylight-saving gaps, choose another time. Repeated clock times use the first occurrence.",
        "reminder": "When should I remind you?", "at_time": "At event time", "before": "{n} minutes before",
        "summary": "Title: {title}\nWhen: {when}\nTimezone: {zone}\nRepeat: {repeat}\nReminder: {lead}",
        "delete_confirm": "Delete this event and its entire recurring series?",
        "not_found": "This event or notification is no longer available.",
        "page": "Page {page}/{pages}", "notifications": "🔔 Pending reminders",
        "ack": "Acknowledge", "snooze": "Remind in 10 minutes", "open_event": "Open event",
        "edit_note": "Editing replaces the event’s future schedule and clears its pending reminders.",
        "expired": "This step has expired. Please start creating the event again.",
        "saved": "✅ Event saved.", "deleted": "✅ Event deleted.",
    },
    "ru": {
        "create_mode": "Создайте событие пошагово или отправьте описание, например: «Стоматолог завтра в 15:00».",
        "guided": "Пошагово", "free_text": "Написать описание",
        "description": "Отправьте описание, например: Стоматолог завтра в 15:00.",
        "when": "Когда? Отправьте ГГГГ-ММ-ДД ЧЧ:ММ, ДД.ММ.ГГГГ ЧЧ:ММ или «завтра в 15:00» (ваш часовой пояс).",
        "title_invalid": "Название должно содержать от 1 до 200 символов.",
        "invalid_when": "Введите будущую дату и время. При переводе часов несуществующее время недопустимо, повторное время означает первый вариант.",
        "reminder": "Когда напомнить?", "at_time": "В момент события", "before": "За {n} минут",
        "summary": "Название: {title}\nКогда: {when}\nЧасовой пояс: {zone}\nПовтор: {repeat}\nНапоминание: {lead}",
        "delete_confirm": "Удалить событие и всю серию повторений?",
        "not_found": "Событие или напоминание больше недоступно.",
        "page": "Страница {page}/{pages}", "notifications": "🔔 Ожидающие напоминания",
        "ack": "Принято", "snooze": "Напомнить через 10 минут", "open_event": "Открыть событие",
        "edit_note": "Изменение заменит будущее расписание и очистит ожидающие напоминания события.",
        "expired": "Время этого шага истекло. Начните создание события заново.",
        "saved": "✅ Событие сохранено.", "deleted": "✅ Событие удалено.",
    },
    "es": {
        "create_mode": "Crea un evento paso a paso o envía una descripción, por ejemplo: «Dentista mañana a las 15:00».",
        "guided": "Paso a paso", "free_text": "Escribir descripción",
        "description": "Envía una descripción, por ejemplo: Dentista mañana a las 15:00.",
        "when": "¿Cuándo? Envía AAAA-MM-DD HH:MM, DD.MM.AAAA HH:MM o «mañana a las 15:00» (tu zona horaria).",
        "title_invalid": "El título debe tener entre 1 y 200 caracteres.",
        "invalid_when": "Introduce una fecha y hora futuras. Las horas inexistentes por cambio de horario no son válidas; las repetidas usan la primera aparición.",
        "reminder": "¿Cuándo te aviso?", "at_time": "Al comenzar", "before": "{n} minutos antes",
        "summary": "Título: {title}\nCuándo: {when}\nZona: {zone}\nRepetir: {repeat}\nAviso: {lead}",
        "delete_confirm": "¿Eliminar este evento y toda su serie recurrente?",
        "not_found": "Este evento o aviso ya no está disponible.",
        "page": "Página {page}/{pages}", "notifications": "🔔 Avisos pendientes",
        "ack": "Confirmar", "snooze": "Recordar en 10 minutos", "open_event": "Abrir evento",
        "edit_note": "La edición sustituye el calendario futuro y borra los avisos pendientes del evento.",
        "expired": "Este paso ha caducado. Vuelve a crear el evento.",
        "saved": "✅ Evento guardado.", "deleted": "✅ Evento eliminado.",
    },
}


def ui(lang: str, key: str, **kwargs) -> str:
    return _STRINGS.get(lang, _STRINGS["en"])[key].format(**kwargs)
