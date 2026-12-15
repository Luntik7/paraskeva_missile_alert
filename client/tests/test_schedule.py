import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from client.scheduled import ScheduledEvents
from scheduled_events import Schedule


class ScheduleTests(unittest.TestCase):
    def test_kyiv_time_weekdays_and_end(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "events.json"
            path.write_text(json.dumps({"timezone": "Europe/Kyiv", "events": [
                {"id": "minute", "title": "Silence", "start": "09:00", "weekdays": ["mon"],
                 "duration_seconds": 60},
                {"id": "disabled", "title": "Disabled", "start": "09:00", "weekdays": ["mon"],
                 "duration_seconds": 60, "enabled": False},
            ]}), encoding="utf-8")
            schedule = Schedule.load(path)
            winter = datetime(2026, 12, 14, 7, 0, tzinfo=timezone.utc)
            summer = datetime(2026, 7, 6, 6, 0, tzinfo=timezone.utc)
            for start in (winter, summer):
                self.assertEqual(schedule.active(start.replace(minute=0, second=0))[0].payload(start)["remaining_ms"], 60000)
                halfway = start.replace(second=30)
                self.assertEqual(len(schedule.active(halfway)), 1)
                self.assertEqual(schedule.active(halfway)[0].payload(halfway)["remaining_ms"], 30000)
                self.assertEqual(schedule.active(start.replace(minute=1)), ())
                self.assertEqual(schedule.active(start.replace(day=start.day + 1)), ())

    def test_previous_day_can_continue_after_midnight(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "events.json"
            path.write_text(json.dumps({"timezone": "Europe/Kyiv", "events": [
                {"id": "late", "title": "Late", "start": "23:59:30", "weekdays": ["mon"],
                 "duration_seconds": 60},
            ]}), encoding="utf-8")
            schedule = Schedule.load(path)
            now = datetime(2026, 12, 14, 22, 0, 0, tzinfo=timezone.utc)
            self.assertEqual(schedule.active(now)[0].payload(now)["remaining_ms"], 30000)


class CountdownTests(unittest.TestCase):
    def test_remaining_time_duplicate_and_dismissal(self):
        state = ScheduledEvents()
        event = {"occurrence_id": "minute:day1", "title": "Silence", "duration_seconds": 60, "remaining_ms": 60000}
        state.apply({"scheduled_events": [event]}, received_at=100)
        self.assertEqual(state.current(100).deadline, 160)
        # A duplicate or delayed snapshot must not extend the deadline.
        state.apply({"scheduled_events": [event]}, received_at=120)
        self.assertEqual(state.current(120).deadline, 160)
        event["remaining_ms"] = 20000
        state.apply({"scheduled_events": [event]}, received_at=125)
        self.assertEqual(state.current(125).deadline, 145)
        self.assertIsNone(state.current(145))
        state.apply({"scheduled_events": []}, received_at=145)
        event.update(occurrence_id="minute:day2", remaining_ms=60000)
        state.apply({"scheduled_events": [event]}, received_at=200)
        state.dismiss("minute:day2")
        state.apply({"scheduled_events": [event]}, received_at=201)
        self.assertIsNone(state.current(201))
