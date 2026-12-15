"""Server-clock schedule; the client never needs its local wall clock."""

import asyncio
import json
import logging
import math
import re
from dataclasses import dataclass
from datetime import datetime, time, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo


logger = logging.getLogger(__name__)
WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
EVENTS_FILE = Path(__file__).with_name("events.json")
DEFAULT_SOUND_PATH = "assets/sounds/metronome.wav"


def normalize_sound_path(value):
    if not isinstance(value, str):
        raise ValueError("sound_path має бути відносним шляхом до WAV-файлу")
    value = value.replace("\\", "/")
    parts = value.split("/")
    if (len(parts) < 3 or parts[:2] != ["assets", "sounds"] or
            any(part in ("", ".", "..") or re.search(r'[<>:"|?*\x00-\x1f]', part) for part in parts) or
            not parts[-1].lower().endswith(".wav")):
        raise ValueError("sound_path має вказувати на WAV у assets/sounds/")
    return value


@dataclass(frozen=True)
class Event:
    id: str
    title: str
    start: time
    weekdays: frozenset[str]
    duration_seconds: int
    enabled: bool
    sound_path: str = DEFAULT_SOUND_PATH


@dataclass(frozen=True)
class Occurrence:
    event: Event
    starts_at: datetime
    ends_at: datetime

    def payload(self, now):
        remaining = math.ceil((self.ends_at - now).total_seconds() * 1000)
        if remaining <= 0:
            return None
        return {
            "id": self.event.id,
            "occurrence_id": f"{self.event.id}:{self.starts_at.isoformat()}",
            "title": self.event.title,
            "duration_seconds": self.event.duration_seconds,
            "sound_path": self.event.sound_path,
            "remaining_ms": min(remaining, self.event.duration_seconds * 1000),
            "starts_at": self.starts_at.isoformat(),
            "ends_at": self.ends_at.isoformat(),
        }


class Schedule:
    def __init__(self, zone, events):
        self.zone = zone
        self.events = events

    @classmethod
    def load(cls, path):
        data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
        zone = ZoneInfo(data["timezone"])
        rows = data["events"]
        if not isinstance(rows, list):
            raise ValueError("events має бути списком")
        entries, ids = [], set()
        for row in rows:
            ident, title, start = row["id"], row["title"], row["start"]
            days, duration = row["weekdays"], row["duration_seconds"]
            enabled = row.get("enabled", True)
            sound_path = normalize_sound_path(row.get("sound_path", DEFAULT_SOUND_PATH))
            if not isinstance(ident, str) or not re.fullmatch(r"[\w-]{1,64}", ident) or ident in ids:
                raise ValueError("id має бути унікальним і непорожнім")
            if not isinstance(title, str) or not title.strip() or len(title) > 160:
                raise ValueError("title має містити назву (до 160 символів)")
            if not isinstance(start, str) or not re.fullmatch(r"\d{2}:\d{2}(?::\d{2})?", start):
                raise ValueError("start має формат ГГ:ХХ або ГГ:ХХ:СС")
            if not isinstance(days, list) or not days or any(day not in WEEKDAYS for day in days):
                raise ValueError("weekdays має містити дні mon–sun")
            if type(duration) is not int or not 1 <= duration <= 86400 or type(enabled) is not bool:
                raise ValueError("duration_seconds: 1–86400; enabled: true/false")
            ids.add(ident)
            entries.append(Event(ident, title, time.fromisoformat(start), frozenset(days), duration, enabled, sound_path))
        return cls(zone, tuple(entries))

    def active(self, now):
        local_date = now.astimezone(self.zone).date()
        now = now.astimezone(timezone.utc)
        result = []
        # Yesterday covers events that continue past midnight.
        for day in (local_date - timedelta(days=2), local_date - timedelta(days=1), local_date):
            for event in self.events:
                if not event.enabled or WEEKDAYS[day.weekday()] not in event.weekdays:
                    continue
                local_start = datetime.combine(day, event.start, tzinfo=self.zone)
                start = local_start.astimezone(timezone.utc)
                # Skip nonexistent local times during the spring DST transition.
                if start.astimezone(self.zone).replace(tzinfo=None) != local_start.replace(tzinfo=None):
                    continue
                end = start + timedelta(seconds=event.duration_seconds)
                if start <= now < end:
                    result.append(Occurrence(event, start, end))
        return tuple(sorted(result, key=lambda item: (item.starts_at, item.event.id)))


async def watch_schedule(state, path=EVENTS_FILE):
    schedule = None
    revision = None
    last_error = None
    while True:
        try:
            info = Path(path).stat()
            current = (info.st_mtime_ns, info.st_size)
            if current != revision:
                schedule = Schedule.load(path)
                revision = current
                logger.info("Розклад подій завантажено: %s", path)
        except (OSError, ValueError, KeyError, TypeError) as error:
            # Invalid edits must not interrupt the alarm service or replace a valid schedule.
            message = str(error)
            if message != last_error:
                logger.warning("Не вдалося завантажити розклад %s: %s", path, error)
                last_error = message
        else:
            last_error = None
        state.publish_scheduled(schedule.active(datetime.now(timezone.utc)) if schedule else ())
        await asyncio.sleep(.25)
