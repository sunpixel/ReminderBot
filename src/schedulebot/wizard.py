"""In-memory wizard state store.

One active wizard per user. State is in-memory only: a process restart
loses in-flight wizard state — acceptable, the user just restarts the
flow. Stale states are removed by `expire_stale` (called from the
scheduler's periodic task).
"""

import datetime as dt
import threading
from dataclasses import dataclass, field
from typing import Callable


@dataclass
class WizardState:
    user_id: int
    kind: str
    data: dict = field(default_factory=dict)
    step: str = ""
    started_at: dt.datetime = field(
        default_factory=lambda: dt.datetime.now(dt.timezone.utc)
    )


class WizardStore:
    def __init__(
        self,
        timeout_seconds: int = 600,
        now: Callable[[], dt.datetime] | None = None,
    ) -> None:
        self.timeout_seconds = timeout_seconds
        self._now = now or (lambda: dt.datetime.now(dt.timezone.utc))
        self._states: dict[int, WizardState] = {}
        self._lock = threading.Lock()

    def start(self, user_id: int, kind: str, initial: dict | None = None) -> None:
        """Start (or replace) the wizard for this user."""
        with self._lock:
            self._states[user_id] = WizardState(
                user_id=user_id,
                kind=kind,
                data=dict(initial or {}),
                started_at=self._now(),
            )

    def get(self, user_id: int) -> WizardState | None:
        with self._lock:
            return self._states.get(user_id)

    def update(self, user_id: int, **fields) -> None:
        """Merge `fields` into state.data and/or set `step`. No-op if no wizard."""
        with self._lock:
            st = self._states.get(user_id)
            if st is None:
                return
            for key, value in fields.items():
                if key == "step":
                    st.step = value
                else:
                    st.data[key] = value

    def cancel(self, user_id: int) -> None:
        with self._lock:
            self._states.pop(user_id, None)

    def expire_stale(self, now: dt.datetime) -> int:
        """Remove wizards older than the timeout. Returns count removed."""
        removed = 0
        with self._lock:
            for uid in list(self._states):
                st = self._states[uid]
                if now - st.started_at > dt.timedelta(seconds=self.timeout_seconds):
                    del self._states[uid]
                    removed += 1
        return removed