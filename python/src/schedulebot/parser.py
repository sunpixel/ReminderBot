"""Rule-based natural-language parser for event input (EN/RU/ES).

Pure module: no Telegram framework, no DB. `parse_event_input` turns free text like
"dentist friday 14:30" / "к врачу пятница 14:30" / "dentista viernes 14:30"
into a `ParseResult` with a title, a naive local fire time and a list of
missing pieces the wizard can ask about.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

__all__ = ["ParseResult", "parse_event_input"]


@dataclass
class ParseResult:
    ok: bool
    title: str | None
    fire_local: datetime | None  # naive user-local wall clock
    missing: list[str] = field(default_factory=list)  # subset of title/date/time
    raw: str = ""


# --- word tables -----------------------------------------------------------

# ISO weekday (Mon=0..Sun=6), longest phrases first inside each alternation.
_WEEKDAYS: dict[str, dict[str, int]] = {
    "en": {
        "monday": 0, "tuesday": 1, "wednesday": 2, "thursday": 3,
        "friday": 4, "saturday": 5, "sunday": 6,
    },
    "ru": {
        "понедельник": 0, "вторник": 1, "среда": 2, "четверг": 3,
        "пятница": 4, "суббота": 5, "воскресенье": 6,
    },
    "es": {
        "lunes": 0, "martes": 1, "miércoles": 2, "miercoles": 2,
        "jueves": 3, "viernes": 4, "sábado": 5, "sabado": 5, "domingo": 6,
    },
}

# Day-offset words; longest first so phrases win over single words.
_DAY_OFFSETS: dict[str, dict[str, int]] = {
    "en": {"tonight": 0, "today": 0, "tomorrow": 1},
    "ru": {"сегодня вечером": 0, "сегодня": 0, "завтра": 1},
    "es": {"esta noche": 0, "mañana": 1, "manana": 1, "hoy": 0},
}

# "next week" phrases.
_NEXT_WEEK: dict[str, str] = {
    "en": r"next\s+week",
    "ru": r"на\s+следующей\s+неделе",
    "es": r"la\s+semana\s+que\s+viene",
}

# Relative "in N minutes" forms.
_RELATIVE: dict[str, re.Pattern[str]] = {
    "en": re.compile(r"\bin\s+(\d{1,3})\s*(?:minutes?|mins?)\b"),
    "ru": re.compile(r"\bчерез\s+(\d{1,3})\s*(?:минут[ау]?|мин\b)"),
    "es": re.compile(r"\ben\s+(\d{1,3})\s*minutos\b"),
}

_TIME_RE = re.compile(r"\b(\d{1,2}):([0-5]\d)\b")
_ABSOLUTE_DATE_RE = re.compile(r"\b(?:\d{4}-\d{2}-\d{2}|\d{1,2}\.\d{1,2}(?:\.\d{4})?)\b")
_HOUR_SHORT_RE = re.compile(r"\b(\d{1,2})\s*ч\b")


def _alternation(words: dict[str, int] | dict[str, str]) -> re.Pattern[str]:
    keys = sorted(words, key=len, reverse=True)
    return re.compile(
        r"(?<!\w)(?:" + "|".join(re.escape(k) for k in keys) + r")(?!\w)",
        re.IGNORECASE,
    )


_WEEKDAY_RES = {lang: _alternation(table) for lang, table in _WEEKDAYS.items()}
_DAYOFFSET_RES = {lang: _alternation(table) for lang, table in _DAY_OFFSETS.items()}
_NEXTWEEK_RES = {lang: re.compile(pat, re.IGNORECASE) for lang, pat in _NEXT_WEEK.items()}


def _strip_spans(text: str, spans: list[tuple[int, int]]) -> str:
    """Remove (start, end) spans from text, collapsing leftover whitespace."""
    if not spans:
        return text
    out: list[str] = []
    pos = 0
    for start, end in sorted(spans):
        out.append(text[pos:start])
        out.append(" ")
        pos = end
    out.append(text[pos:])
    return "".join(out)


def _find_spans(text: str, pattern: re.Pattern[str]) -> list[tuple[int, int]]:
    return [(m.start(), m.end()) for m in pattern.finditer(text)]


# --- parsing ---------------------------------------------------------------


def parse_event_input(
    text: str, lang: str, now: datetime, tz: ZoneInfo
) -> ParseResult:
    """Parse free-form event text. `now` must be timezone-aware (UTC).

    Ambiguity rules (per design):
    - a bare weekday means the next future occurrence of that weekday;
    - a bare time with no date means today if still in the future, else
      tomorrow;
    - an explicit past date/time is flagged (ok=False), never moved.
    """
    raw = text or ""
    q = raw.strip()
    local_now = now.astimezone(tz).replace(tzinfo=None)

    if not q:
        return ParseResult(False, None, None, ["title", "date", "time"], raw)

    lang = lang if lang in _WEEKDAYS else "en"
    spans: list[tuple[int, int]] = []
    fire_local: datetime | None = None
    date: datetime.date | None = None
    time: tuple[int, int] | None = None


    # 1) Relative "in N minutes" — gives a complete fire time on its own.
    rel_minutes: int | None = None
    m = _RELATIVE[lang].search(q)
    if m:
        rel_minutes = int(m.group(1))
        spans.append((m.start(), m.end()))

    # 2) Absolute time: HH:MM / H:MM, then the "N ч" short form.
    m = _TIME_RE.search(q)
    if m and int(m.group(1)) <= 23:
        time = (int(m.group(1)), int(m.group(2)))
        spans.append((m.start(), m.end()))
    else:
        m = _HOUR_SHORT_RE.search(q)
        if m and int(m.group(1)) <= 23:
            time = (int(m.group(1)), 0)
            spans.append((m.start(), m.end()))

    # 3) Explicit calendar date, then date keywords.
    absolute = _ABSOLUTE_DATE_RE.search(q)
    invalid_date = False
    if absolute and rel_minutes is None:
        value = absolute.group(0)
        fmt = "%Y-%m-%d" if "-" in value else ("%d.%m.%Y" if value.count(".") == 2 else "%d.%m")
        try:
            if fmt == "%d.%m":
                date = datetime.strptime(value + f".{local_now.year}", "%d.%m.%Y").date()
            else:
                date = datetime.strptime(value, fmt).date()
        except ValueError:
            invalid_date = True
        spans.append(absolute.span())
    if rel_minutes is None and absolute is None:
        m = _NEXTWEEK_RES[lang].search(q)
        if m:
            date = local_now.date() + timedelta(days=7)

            spans.append((m.start(), m.end()))
        else:
            m = _DAYOFFSET_RES[lang].search(q)
            if m:
                word = m.group(0).lower()
                offset = _DAY_OFFSETS[lang][word]
                date = local_now.date() + timedelta(days=offset)

                spans.append((m.start(), m.end()))
            else:
                m = _WEEKDAY_RES[lang].search(q)
                if m:
                    word = m.group(0).lower()
                    target = _WEEKDAYS[lang][word]
                    date = _next_weekday(local_now.date(), target, time, local_now)

                    spans.append((m.start(), m.end()))

    leftover = _strip_spans(q, spans)
    title = re.sub(r"\s+", " ", leftover).strip(" \t,.;:!?-—–\"'()")
    if spans:
        # Date/time glue at the edge of a description is not part of its title.
        glue = {"en": r"(?:at|on)", "ru": r"(?:в|во)", "es": r"(?:a\s+las|a\s+la|el)"}[lang]
        title = re.sub(rf"(?:\s+|^)(?:{glue}\s*)+$", "", title, flags=re.IGNORECASE).strip()
    if not title or not re.search(r"\w", title, re.UNICODE):
        title = None

    # 4) Assemble the fire time.
    missing: list[str] = []
    if time is None and rel_minutes is None:
        missing.append("time")
    if date is None and rel_minutes is None:
        missing.append("date")
    if title is None:
        missing.insert(0, "title")

    bare_time = False
    if rel_minutes is not None:
        fire_local = local_now + timedelta(minutes=rel_minutes)
    elif time is not None:
        if date is None:
            # Bare time, no date: today if still future, else tomorrow.
            date = local_now.date()
            bare_time = True
        fire_local = datetime.combine(date, datetime.min.time()).replace(
            hour=time[0], minute=time[1]
        )
        if bare_time and fire_local < local_now:
            fire_local += timedelta(days=1)
    # date-only: fire stays None and the wizard asks for the missing time.

    if invalid_date:
        fire_local = None
    ok = title is not None and fire_local is not None and fire_local >= local_now
    return ParseResult(ok, title, fire_local, missing, raw)


def _next_weekday(
    today, target_iso: int, time: tuple[int, int] | None, local_now: datetime
):
    """Next occurrence of target_iso; same day only if its time is future."""
    delta = (target_iso - today.weekday()) % 7
    day = today + timedelta(days=delta)
    if delta == 0 and time is not None:
        candidate = local_now.replace(hour=time[0], minute=time[1],
                                      second=0, microsecond=0)
        if candidate <= local_now:
            day += timedelta(days=7)
    return day
