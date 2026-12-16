"""Read-only Google OAuth primitives. No tokens or callback URLs are logged."""

import datetime as dt
import hashlib
import secrets
from urllib.parse import urlencode

from cryptography.fernet import Fernet, InvalidToken

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
REVOKE_URL = "https://oauth2.googleapis.com/revoke"
REDIRECT_URI = "http://localhost:8080/oauth/google/callback"
SCOPES = (
    "https://www.googleapis.com/auth/calendar.calendarlist.readonly",
    "https://www.googleapis.com/auth/calendar.events.readonly",
)
STATE_LIFETIME = dt.timedelta(minutes=10)


class CalendarError(RuntimeError):
    """A user-safe error; never attach HTTP payloads or credentials."""


class TokenCipher:
    def __init__(self, key: str):
        try:
            self._fernet = Fernet(key.encode("ascii"))
        except (ValueError, TypeError, UnicodeError):
            raise CalendarError("Google token encryption key is missing or invalid.") from None

    def encrypt(self, value: str) -> str:
        return self._fernet.encrypt(value.encode()).decode("ascii")

    def decrypt(self, value: str | None) -> str | None:
        if value is None:
            return None
        try:
            return self._fernet.decrypt(value.encode("ascii")).decode()
        except (InvalidToken, ValueError, UnicodeError):
            raise CalendarError("Google credentials cannot be decrypted; reconnect the account.") from None


def state_digest(state: str) -> str:
    return hashlib.sha256(state.encode()).hexdigest()


def authorization_url(client_id: str, state: str) -> str:
    return AUTH_URL + "?" + urlencode({
        "client_id": client_id,
        "redirect_uri": REDIRECT_URI,
        "response_type": "code",
        "scope": " ".join(SCOPES),
        "access_type": "offline",
        "prompt": "consent",
        "state": state,
    })


def new_state() -> str:
    return secrets.token_urlsafe(32)
