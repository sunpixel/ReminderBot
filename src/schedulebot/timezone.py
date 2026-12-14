"""Resolve typed city/region text to an IANA timezone name.

Small built-in lookup, no network. Case-insensitive. Accepts IANA names
directly ("Europe/Berlin") and common city names in EN/RU/ES.
"""

import difflib
from zoneinfo import available_timezones

# Common IANA zones offered as buttons; also a resolution priority list.
SHORTLIST = [
    "Europe/London",
    "Europe/Berlin",
    "Europe/Madrid",
    "Europe/Moscow",
    "America/New_York",
    "America/Chicago",
    "America/Denver",
    "America/Los_Angeles",
    "America/Sao_Paulo",
    "Asia/Dubai",
    "Asia/Tokyo",
    "Asia/Shanghai",
]

# Typed text -> IANA zone. Includes EN/RU/ES spellings of common cities.
_CITY_TO_TZ: dict[str, str] = {}


def _add(names: list[str], zone: str) -> None:
    for name in names:
        _CITY_TO_TZ[name.lower()] = zone


_add(["utc", "gmt"], "UTC")
_add(["london", "лондон"], "Europe/London")
_add(["berlin", "берлин"], "Europe/Berlin")
_add(["madrid", "мадрид"], "Europe/Madrid")
_add(["moscow", "москва", "moscú"], "Europe/Moscow")
_add(["paris", "париж"], "Europe/Paris")
_add(["new york", "nyc", "нью-йорк"], "America/New_York")
_add(["chicago", "чикаго", "чихаго"], "America/Chicago")
_add(["denver", "денвер"], "America/Denver")
_add(["los angeles", "лос-анджелес"], "America/Los_Angeles")
_add(["sao paulo", "сан-паулу", "сао паоло"], "America/Sao_Paulo")
_add(["dubai", "дубай", "дубаи"], "Asia/Dubai")
_add(["tokyo", "токио", "токіо"], "Asia/Tokyo")
_add(["shanghai", "шанхай"], "Asia/Shanghai")
_add(["kolkata", "calcutta"], "Asia/Kolkata")

_ALL_ZONES = frozenset(available_timezones())
_LOWER_TO_ZONE = {zone.lower(): zone for zone in _ALL_ZONES}


def resolve_city(query: str) -> str | None:
    """Map typed city/region text to an IANA name, or None.

    Resolution order:
    1. exact built-in city lookup (case-insensitive);
    2. exact IANA zone name (case-sensitive, then case-insensitive);
    3. IANA name whose city part matches (e.g. "berlin" -> Europe/Berlin);
    4. close fuzzy match against IANA names (>= 0.9 similarity).
    """
    q = query.strip()
    if not q:
        return None
    ql = q.lower()

    hit = _CITY_TO_TZ.get(ql)
    if hit:
        return hit

    if q in _ALL_ZONES:
        return q

    hit = _LOWER_TO_ZONE.get(ql)
    if hit:
        return hit

    # "berlin" -> Europe/Berlin
    for zone in _ALL_ZONES:
        if zone.lower().split("/")[-1] == ql.replace("_", " "):
            return zone

    close = difflib.get_close_matches(ql, sorted(_LOWER_TO_ZONE), n=1, cutoff=0.9)
    return _LOWER_TO_ZONE[close[0]] if close else None