import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from propertime_wifi import main
from propertime_wifi.config import Config
from propertime_wifi.site import DailyPunches, SiteError
from propertime_wifi.state import StateStore


class StartAutomationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Path(tmp.name) / "state.sqlite3"
        self.store = StateStore(self.db)
        self.addCleanup(self.store.close)
        self.now = datetime(2026, 1, 5, 14, 0, tzinfo=timezone.utc)
        self.day = self.now.date().isoformat()
        self.request = self.day + "/explicit-start"
        self.config = Config(enabled=True, timezone="UTC", notify_on_success=False,
                             start_request=self.request)
        self.store.record_entry(self.day, "07:00", self.now.replace(hour=7))
        self.store.record_exit(self.day, "09:00", self.now.replace(hour=9))

        for name, value in (("STATE_DB", self.db), ("LOGIN_REQUIRED", self.db.with_suffix(".required")),
                            ("PAUSE_FILE", self.db.with_suffix(".pause")), ("STOP", False)):
            p = patch.object(main, name, value)
            p.start()
            self.addCleanup(p.stop)
        p = patch.object(main, "now_in", return_value=self.now)
        p.start()
        self.addCleanup(p.stop)
        p = patch.object(main, "ProperTimeSite")
        self.site = p.start().return_value.__enter__.return_value
        self.addCleanup(p.stop)
        self.site.ensure_entry.return_value = ("07:00", False)
        self.site.daily_punches.return_value = DailyPunches(["07:00"], ["09:00"])

    def start(self):
        main.run_cycle(self.config, self.store, start_request=self.request)

    def test_start_after_closed_interval_adds_once_and_resets_schedule(self):
        def add(punches, reserve):
            self.assertTrue(reserve("09:00"))
            return "14:00"

        self.site.add_entry.side_effect = add
        self.start()
        state = self.store.get_day(self.day)
        self.assertEqual((state.entry_time, state.active_entry_time), ("07:00", "14:00"))
        self.assertIsNone(state.latest_exit_at)
        self.site.replace_exit_and_task.assert_not_called()
        # Even if that interval closes, reloading the same request cannot start another.
        self.site.daily_punches.return_value = DailyPunches(["07:00", "14:00"], ["09:00", "14:01"])
        self.start()
        self.site.add_entry.assert_called_once()
        self.assertTrue(self.store.start_pending(self.day + "/next-click", self.day))
        self.assertFalse(self.store.start_pending(self.request, "2026-01-06"))

    def test_open_later_interval_is_adopted_even_if_the_first_exit_is_due(self):
        self.site.daily_punches.return_value = DailyPunches(["07:00", "13:45"], ["09:00"])
        self.start()
        self.site.add_entry.assert_not_called()
        self.site.replace_exit_and_task.assert_not_called()
        self.assertEqual(self.store.get_day(self.day).active_entry_time, "13:45")
        self.assertFalse(self.store.start_pending(self.request, self.day))

    def test_ordinary_service_restart_does_not_open_an_interval(self):
        self.site.replace_exit_and_task.return_value = "14:00"
        main.run_cycle(self.config, self.store)
        self.site.add_entry.assert_not_called()

    def test_empty_day_consumes_request_with_first_punch(self):
        tomorrow = self.now.replace(day=6)
        day = tomorrow.date().isoformat()
        token = day + "/fresh-start"
        def first_entry(saved, reserve):
            self.assertIsNone(saved)
            self.assertTrue(reserve())
            return "14:00", True
        self.site.ensure_entry.side_effect = first_entry
        self.site.daily_punches.return_value = DailyPunches(["14:00"], [])
        with patch.object(main, "now_in", return_value=tomorrow):
            main.run_cycle(self.config, self.store, start_request=token)
        self.site.add_entry.assert_not_called()
        self.assertFalse(self.store.start_pending(token, day))
        self.assertEqual(self.store.get_day(day).entry_time, "14:00")

    def test_pause_before_additional_punch_leaves_request_pending(self):
        def pause(punches, reserve):
            main.PAUSE_FILE.write_text(self.day)
            reserve("09:00")
            self.fail("Unexpected punch after pause")

        self.site.add_entry.side_effect = pause
        self.start()
        self.assertTrue(self.store.start_pending(self.request, self.day))
        self.assertTrue(self.store.reserve_additional_entry(self.day, "09:00"))

    def test_unconfirmed_click_is_not_replayed(self):
        def lost_response(punches, reserve):
            self.assertTrue(reserve("09:00"))
            raise SiteError("Lost response")

        self.site.add_entry.side_effect = lost_response
        with patch.object(main, "notify"), self.assertRaisesRegex(SiteError, "Lost response"):
            self.start()
        self.assertFalse(self.store.start_pending(self.request, self.day))
        self.assertFalse(self.store.reserve_additional_entry(self.day, "09:00"))
        self.site.daily_punches.return_value = DailyPunches(["07:00", "14:00"], ["09:00"])
        self.start()
        self.site.add_entry.assert_called_once()

    def test_failed_start_retries_on_target_wifi_while_schedule_would_wait(self):
        self.store.record_entry(self.day, "13:00", self.now.replace(hour=13))
        calls = []

        def cycle(config, store, *, start_request):
            calls.append(start_request)
            if len(calls) == 1:
                raise SiteError("Network temporarily unavailable")
            main.STOP = True

        with patch.object(main, "current_network"), patch.object(main, "matches_target",
                side_effect=[False, True, True, True]), patch.object(main.time, "monotonic",
                side_effect=[0, 20, 40, 80]), patch.object(main.time, "sleep"), \
                patch.object(main, "run_cycle", side_effect=cycle), self.assertLogs(level="ERROR"):
            main.service_loop(self.config)
        self.assertEqual(calls, [self.request, self.request])
