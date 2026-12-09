import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from propertime_wifi.state import StateStore


class StateTests(unittest.TestCase):
    def test_records_one_daily_state_and_replaces_exit(self):
        with tempfile.TemporaryDirectory() as directory:
            store = StateStore(Path(directory) / "state.sqlite3")
            now = datetime(2026, 11, 23, 9, 0, tzinfo=timezone.utc)
            store.record_entry("2026-11-23", "09:00", now)
            store.record_exit("2026-11-23", "15:00", now)
            store.record_exit("2026-11-23", "15:15", now)
            state = store.get_day("2026-11-23")
            self.assertEqual(state.entry_time, "09:00")
            self.assertEqual(state.latest_exit_time, "15:15")
            self.assertTrue(store.reserve_additional_entry("2026-11-23", "15:15"))
            self.assertFalse(store.reserve_additional_entry("2026-11-23", "15:15"))
            active = datetime(2026, 11, 23, 16, 0, tzinfo=timezone.utc)
            store.record_active_entry("2026-11-23", "16:00", active)
            state = store.get_day("2026-11-23")
            self.assertEqual(state.entry_time, "09:00")
            self.assertEqual(state.active_entry_time, "16:00")
            self.assertEqual(state.entry_at, active.isoformat())
            self.assertIsNone(state.latest_exit_time)
            self.assertIsNone(state.latest_exit_at)
            count = store.connection.execute("SELECT COUNT(*) FROM daily_state").fetchone()[0]
            self.assertEqual(count, 1)
            store.close()


if __name__ == "__main__":
    unittest.main()

