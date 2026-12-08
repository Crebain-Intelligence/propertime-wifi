import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import Mock, patch
from zoneinfo import ZoneInfo

from propertime_wifi import main
from propertime_wifi.config import Config
from propertime_wifi.state import StateStore


class DailyPauseTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.marker = Path(directory.name) / "paused-date"
        self.store = StateStore(Path(directory.name) / "state.sqlite3")
        self.addCleanup(self.store.close)
        self.config = Config(enabled=True, notify_on_success=False, timezone="UTC")
        self.now = datetime(2026, 11, 24, 19, tzinfo=ZoneInfo(self.config.timezone))
        self.day = self.now.date().isoformat()
        for name, value in (("PAUSE_FILE", self.marker), ("LOGIN_REQUIRED", self.marker.with_suffix(".required")),
                            ("now_in", Mock(return_value=self.now))):
            override = patch.object(main, name, value)
            override.start()
            self.addCleanup(override.stop)
        browser = patch.object(main, "ProperTimeSite")
        self.browser = browser.start()
        self.addCleanup(browser.stop)
        self.site = self.browser.return_value.__enter__.return_value
        self.site.daily_punches.return_value = None

    def test_fresh_cycle_respects_saved_pause_until_resume_or_new_date(self):
        self.marker.write_text(self.day)
        main.run_cycle(self.config, self.store)
        self.browser.assert_not_called()
        self.site.ensure_entry.return_value = ("18:00", False)
        self.marker.unlink()
        main.run_cycle(self.config, self.store)
        self.marker.write_text(self.day)
        main.now_in.return_value = self.now + timedelta(days=1)
        main.run_cycle(self.config, self.store)
        self.assertEqual(self.browser.call_count, 2)

    def test_service_skips_reconnects_until_next_reporting_day(self):
        self.marker.write_text(self.day)
        tomorrow = self.now + timedelta(days=1)
        # Connected, disconnected, reconnected today, then wakes connected tomorrow.
        main.now_in.side_effect = [self.now + timedelta(seconds=20 * i) for i in range(3)] + [tomorrow]
        with patch.object(main, "STATE_DB", self.marker.with_suffix(".db")), \
                patch.object(main, "STOP", False), patch.object(main, "current_network"), \
                patch.object(main, "matches_target", side_effect=[True, False, True, True]), \
                patch.object(main.time, "sleep"), patch.object(main, "run_cycle") as cycle:
            def finish(config, store):
                self.assertEqual(main.now_in.call_count, 4)
                main.STOP = True
            cycle.side_effect = finish
            main.service_loop(self.config)
            cycle.assert_called_once()

    def test_pause_during_entry_lookup_preserves_entry_reservation(self):
        def lookup(recorded, reserve):
            self.marker.write_text(self.day)
            reserve()
            self.fail("A paused lookup must not send a punch")

        self.site.ensure_entry.side_effect = lookup
        main.run_cycle(self.config, self.store)
        self.assertTrue(self.store.reserve_entry(self.day))
        self.site.screenshot.assert_not_called()

    def test_pause_before_due_exit_preserves_existing_report(self):
        def lookup(recorded, reserve):
            self.marker.write_text(self.day)
            return "08:00", False

        self.site.ensure_entry.side_effect = lookup
        main.run_cycle(self.config, self.store)
        self.site.replace_exit_and_task.assert_not_called()
        self.assertIsNone(self.store.get_day(self.day).latest_exit_at)
