import unittest
from datetime import datetime, timedelta, timezone

from propertime_wifi.schedule import decide


class ScheduleTests(unittest.TestCase):
    def setUp(self):
        self.entry = datetime(2026, 11, 23, 9, 0, tzinfo=timezone.utc)

    def test_enters_when_entry_is_missing(self):
        result = decide(self.entry, None, None, 6, 15)
        self.assertEqual(result.action, "enter")

    def test_waits_until_six_hours(self):
        result = decide(self.entry + timedelta(hours=5, minutes=59), self.entry, None, 6, 15)
        self.assertEqual(result.action, "wait")

    def test_exits_at_six_hours(self):
        result = decide(self.entry + timedelta(hours=6), self.entry, None, 6, 15)
        self.assertEqual(result.action, "exit")

    def test_refreshes_exactly_every_fifteen_minutes(self):
        first_exit = self.entry + timedelta(hours=6)
        before = decide(first_exit + timedelta(minutes=14, seconds=59), self.entry, first_exit, 6, 15)
        due = decide(first_exit + timedelta(minutes=15), self.entry, first_exit, 6, 15)
        self.assertEqual(before.action, "wait")
        self.assertEqual(due.action, "exit")


if __name__ == "__main__":
    unittest.main()

