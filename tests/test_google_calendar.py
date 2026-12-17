import os
import unittest
from datetime import datetime, timedelta
from unittest.mock import patch

from integrations.google_calendar import MONTERREY, available_slots


class _Request:
    def __init__(self, value):
        self.value = value

    def execute(self):
        return self.value


class _CalendarService:
    def __init__(self, busy):
        self.busy = busy
        self.query_body = None

    def freebusy(self):
        return self

    def query(self, body):
        self.query_body = body
        calendar_id = body["items"][0]["id"]
        return _Request({"calendars": {calendar_id: {"busy": self.busy}}})


class GoogleCalendarAvailabilityTests(unittest.TestCase):
    def setUp(self):
        self.environment = patch.dict(
            os.environ,
            {
                "GOOGLE_CREDENTIALS_JSON": "{}",
                "GOOGLE_CALENDAR_ID": "teacher-calendar",
            },
        )
        self.environment.start()
        self.addCleanup(self.environment.stop)

    def test_freebusy_hides_overlaps_and_three_day_window_expands_only_when_needed(self):
        now = datetime(2026, 12, 14, 8, 0, tzinfo=MONTERREY)
        busy_service = _CalendarService(
            [
                {
                    "start": "2026-12-14T10:00:00-06:00",
                    "end": "2026-12-14T10:30:00-06:00",
                }
            ]
        )
        result = available_slots(now=now, service=busy_service)
        starts = [datetime.fromisoformat(slot["start"]) for slot in result["slots"]]
        self.assertEqual(result["time_zone"], "America/Monterrey")
        self.assertFalse(result["extended"])
        self.assertTrue(all(slot.date() <= now.date() + timedelta(days=2) for slot in starts))
        self.assertFalse(
            any(
                slot.date() == now.date()
                and slot.hour == 10
                and slot.minute in (0, 15)
                for slot in starts
            )
        )
        self.assertTrue(
            any(
                slot.date() == now.date() and slot.hour == 10 and slot.minute == 30
                for slot in starts
            )
        )

        no_nearby_service = _CalendarService(
            [
                {
                    "start": "2026-12-14T08:00:00-06:00",
                    "end": "2026-12-17T00:00:00-06:00",
                }
            ]
        )
        expanded = available_slots(now=now, service=no_nearby_service)
        expanded_dates = [
            datetime.fromisoformat(slot["start"]).date()
            for slot in expanded["slots"]
        ]
        self.assertTrue(expanded["extended_due_to_no_nearby_slots"])
        self.assertTrue(expanded_dates)
        self.assertTrue(
            all(day >= now.date() + timedelta(days=3) for day in expanded_dates)
        )


if __name__ == "__main__":
    unittest.main()
