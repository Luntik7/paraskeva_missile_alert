"""Countdown state anchored to monotonic time, not the workstation clock."""

import logging
import re
import time
from collections import OrderedDict
from dataclasses import dataclass


logger = logging.getLogger(__name__)
DEFAULT_SOUND_PATH = "assets/sounds/metronome.wav"


def normalize_sound_path(value):
    # Treat server-provided audio paths as untrusted; never read arbitrary paths.
    if not isinstance(value, str):
        raise ValueError("Некоректний sound_path")
    value = value.replace("\\", "/")
    parts = value.split("/")
    if (len(parts) < 3 or parts[:2] != ["assets", "sounds"] or
            any(part in ("", ".", "..") or re.search(r'[<>:"|?*\x00-\x1f]', part) for part in parts) or
            not parts[-1].lower().endswith(".wav")):
        raise ValueError("Некоректний sound_path")
    return value


@dataclass(frozen=True)
class Countdown:
    occurrence_id: str
    title: str
    deadline: float
    sound_path: str = DEFAULT_SOUND_PATH


class ScheduledEvents:
    def __init__(self):
        self.active = []
        self.deadlines = OrderedDict()
        self.dismissed = set()

    def apply(self, snapshot, received_at=None):
        received_at = time.monotonic() if received_at is None else received_at
        rows = snapshot.get("scheduled_events", [])
        if not isinstance(rows, list):
            logger.warning("Некоректний список запланованих подій")
            return
        active = []
        for row in rows:
            try:
                ident, title = row["occurrence_id"], row["title"]
                remaining, duration = row["remaining_ms"], row["duration_seconds"]
                sound_path = normalize_sound_path(row.get("sound_path", DEFAULT_SOUND_PATH))
                if (not isinstance(ident, str) or not ident or not isinstance(title, str) or
                        not title or type(remaining) is not int or type(duration) is not int or
                        not 0 < remaining <= duration * 1000 <= 86400000):
                    raise ValueError("Некоректні поля події")
            except (KeyError, ValueError, TypeError):
                logger.warning("Пропущено некоректну заплановану подію")
                continue
            deadline = received_at + remaining / 1000
            # Repeated snapshots or reconnection must never extend the countdown.
            deadline = min(deadline, self.deadlines.get(ident, deadline))
            self.deadlines[ident] = deadline
            self.deadlines.move_to_end(ident)
            active.append(Countdown(ident, title, deadline, sound_path))
        self.active = active
        while len(self.deadlines) > 256:
            ident, _ = self.deadlines.popitem(last=False)
            self.dismissed.discard(ident)

    def current(self, now=None):
        now = time.monotonic() if now is None else now
        return next((item for item in self.active if item.deadline > now and
                     item.occurrence_id not in self.dismissed), None)

    def dismiss(self, ident):
        self.dismissed.add(ident)
