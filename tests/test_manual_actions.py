import tempfile
import unittest
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from unittest.mock import patch
from zoneinfo import ZoneInfo

from propertime_wifi import main
from propertime_wifi.config import Config
from propertime_wifi.site import DailyPunches, SiteError
from propertime_wifi.state import StateStore


class ManualActionTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.store = StateStore(Path(directory.name) / "state.sqlite3")
        self.addCleanup(self.store.close)
        self.config = Config(enabled=True, notify_on_success=False, timezone="UTC")
        self.now = datetime(2026, 11, 30, 10, 30, tzinfo=ZoneInfo(self.config.timezone))
        self.day = self.now.date().isoformat()

        now = patch.object(main, "now_in", return_value=self.now)
        now.start()
        self.addCleanup(now.stop)
        browser = patch.object(main, "ProperTimeSite")
        self.browser = browser.start()
        self.addCleanup(browser.stop)
        self.site = self.browser.return_value.__enter__.return_value
        self.site.daily_punches.return_value = None

    def test_failed_screenshot_preserves_load_error_and_allows_later_entry(self):
        self.site.open_today.side_effect = SiteError("ProperTime timed out loading the reporting page twice.")
        self.site.screenshot.side_effect = RuntimeError("No page")
        with self.assertLogs(level="ERROR"), self.assertRaisesRegex(SiteError, "timed out"):
            main.manual_entry(self.config, self.store)
        self.site.ensure_entry.assert_not_called()
        self.assertTrue(self.store.reserve_entry(self.day))

    def test_manual_entry_records_a_new_entry_without_running_exit(self):
        self.site.ensure_entry.return_value = ("10:30", True)

        main.manual_entry(self.config, self.store)

        state = self.store.get_day(self.day)
        self.assertEqual(state.entry_time, "10:30")
        self.assertIsNotNone(state.entry_at)
        self.site.replace_exit_and_task.assert_not_called()

    def test_manual_entry_confirms_an_existing_website_entry(self):
        self.site.ensure_entry.return_value = ("09:15", False)

        main.manual_entry(self.config, self.store)

        self.assertEqual(self.store.get_day(self.day).entry_time, "09:15")

    def test_manual_entry_adds_an_interval_after_a_complete_pair(self):
        self.store.record_entry(self.day, "07:30", self.now.replace(hour=7, minute=30))
        self.store.record_exit(self.day, "09:01", self.now.replace(hour=9, minute=1))
        punches = DailyPunches(["07:30"], ["09:01"])
        self.site.daily_punches.return_value = punches

        def add_entry(current, reserve):
            self.assertEqual(current, punches)
            self.assertTrue(reserve("09:01"))
            return "10:30"

        self.site.add_entry.side_effect = add_entry
        main.manual_entry(self.config, self.store)

        state = self.store.get_day(self.day)
        self.assertEqual(state.entry_time, "07:30")
        self.assertEqual(state.active_entry_time, "10:30")
        self.assertEqual(datetime.fromisoformat(state.entry_at).strftime("%H:%M"), "10:30")
        self.assertIsNone(state.latest_exit_time)
        self.assertIsNone(state.latest_exit_at)

    def test_manual_entry_does_not_duplicate_an_open_interval(self):
        self.store.record_entry(self.day, "07:30", self.now.replace(hour=7, minute=30))
        self.site.daily_punches.return_value = DailyPunches(
            ["07:30", "10:15"], ["09:01"]
        )

        main.manual_entry(self.config, self.store)

        self.site.add_entry.assert_not_called()
        state = self.store.get_day(self.day)
        self.assertEqual(state.active_entry_time, "10:15")
        self.assertIsNone(state.latest_exit_time)
        self.assertEqual(datetime.fromisoformat(state.entry_at).strftime("%H:%M"), "10:15")
        self.assertIsNone(state.latest_exit_at)

    def test_reconcile_removes_cached_exit_after_an_open_interval_is_verified(self):
        self.store.record_entry(self.day, "07:30", self.now.replace(hour=7, minute=30))
        self.store.record_active_entry(self.day, "10:15", self.now.replace(minute=15))
        self.store.observe_exit(self.day, "10:20", self.now)
        punches = DailyPunches(["07:30", "10:15"], ["09:01"])
        main.reconcile_intervals(self.config, self.store, self.site, self.now, punches)
        self.assertIsNone(self.store.get_day(self.day).latest_exit_time)

    def test_reconcile_displays_both_times_from_latest_completed_interval(self):
        punches = DailyPunches(["07:30", "10:15"], ["09:01", "10:25"])
        main.reconcile_intervals(self.config, self.store, self.site, self.now, punches)
        state = self.store.get_day(self.day)
        self.assertEqual((state.active_entry_time, state.latest_exit_time), ("10:15", "10:25"))
        self.assertEqual(state.entry_time, "07:30")

    def test_manual_exit_requires_a_confirmed_entry(self):
        with self.assertRaisesRegex(SiteError, "Record or confirm"):
            main.manual_exit(self.config, self.store)

        self.browser.assert_not_called()

    def test_manual_exit_runs_the_same_exit_and_task_replacement(self):
        self.store.record_entry(self.day, "09:15", self.now)
        self.site.ensure_entry.return_value = ("09:15", False)
        self.site.replace_exit_and_task.return_value = "10:30"

        main.manual_exit(self.config, self.store)

        self.site.replace_exit_and_task.assert_called_once_with(
            "09:15", self.now, expect_existing_exit=False
        )
        state = self.store.get_day(self.day)
        self.assertEqual(state.latest_exit_time, "10:30")
        self.assertIsNotNone(state.latest_exit_at)

    @patch.object(main, "configure_logging")
    @patch.object(main, "notify")
    def test_menu_handles_its_own_notifications_without_muting_other_manual_updates(self, notify, _logging):
        config = replace(self.config, notify_on_success=True)
        self.site.ensure_entry.return_value = ("09:15", True)
        self.site.replace_exit_and_task.return_value = "10:30"
        with tempfile.TemporaryDirectory() as directory, \
                patch.object(main, "STATE_DB", Path(directory) / "state.sqlite3"), \
                patch.object(Config, "load", return_value=config):
            def run(command, *options):
                with patch("sys.argv", ["propertime", command, "--config", "config.json", *options]):
                    self.assertEqual(main.main(), 0)

            run("manual-entry", "--app-notifies")
            self.site.ensure_entry.return_value = ("09:15", False)
            run("manual-exit", "--app-notifies")
            notify.assert_not_called()
            run("manual-exit")
            notify.assert_called_once_with("ProperTime", "Exit and task row updated to 10:30")
