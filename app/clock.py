"""Injectable clocks. All timers run on *business time* (the time the business rules talk
about: "40 minutes after the invite"). `ScaledClock` makes business time run TIME_SCALE
times faster than the wall clock for demos; `ManualClock` only moves when told to, so
tests and the eval harness never sleep."""
from __future__ import annotations

import threading
import time
from datetime import datetime, timedelta, timezone


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class ScaledClock:
    def __init__(self, scale: float = 1.0):
        self.scale = scale
        self._t0_real = time.monotonic()
        self._t0_business = utcnow()

    def now(self) -> datetime:
        elapsed = (time.monotonic() - self._t0_real) * self.scale
        return self._t0_business + timedelta(seconds=elapsed)


class ManualClock:
    def __init__(self, start: datetime | None = None):
        self._now = start or datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc)
        self._lock = threading.Lock()

    def now(self) -> datetime:
        with self._lock:
            return self._now

    def advance(self, minutes: float = 0, seconds: float = 0) -> datetime:
        with self._lock:
            self._now += timedelta(minutes=minutes, seconds=seconds)
            return self._now
