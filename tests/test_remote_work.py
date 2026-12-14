from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from propertime_wifi import main
from propertime_wifi.activity import Activity, idle_seconds
from propertime_wifi.config import Config, ConfigError
from propertime_wifi.site import DailyPunches, SiteError
from propertime_wifi.state import StateStore
from propertime_wifi.wifi import NetworkIdentity


class ActivityTests(unittest.TestCase):
    def test_mac_idle_nanoseconds_and_unavailable_samples(self):
        with patch("propertime_wifi.activity.subprocess.check_output", side_effect=[
            '  "HIDIdleTime" = 30250000000', "", subprocess.TimeoutExpired("ioreg", 5)
        ]):
            self.assertEqual(idle_seconds(), 30.25)
            with self.assertLogs(level="WARNING"):
                self.assertIsNone(idle_seconds())
                self.assertIsNone(idle_seconds())

    def test_one_input_then_inactivity_and_sleep_do_not_qualify(self):
        activity = Activity()
        for stamp in range(0, 700, 20):
            self.assertFalse(activity.sustained(stamp, stamp, 10, 20))
        for stamp in range(700, 1100, 20):
            self.assertFalse(activity.sustained(stamp, 0, 10, 20))
        self.assertFalse(activity.sustained(1700, 0, 10, 20))
        self.assertFalse(activity.sustained(1720, None, 10, 20))
        self.assertIsNone(activity.first)

    def test_config_defaults_and_validation(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            raw = dict(enabled=True, target_ssid="Office", project="Project", task="Task")
            path.write_text(json.dumps(raw))
            config = Config.load(path)
            self.assertTrue(config.remote_enabled)
            self.assertEqual((config.remote_hours, config.remote_activity_minutes,
                              config.office_delay_minutes, config.return_idle_minutes), (9, 10, 10, 15))
            for key, value in (("remote_hours", 0), ("remote_enabled", "true"),
                               ("remote_activity_minutes", False), ("office_delay_minutes", -1),
                               ("return_idle_minutes", 121)):
                with self.subTest(key=key), self.assertRaisesRegex(ConfigError, key):
                    path.write_text(json.dumps({**raw, key: value}))
                    Config.load(path)


class RemoteServiceTests(unittest.TestCase):
    """Drive the actual polling loop and reopen the SQLite store on every restart."""

    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.config = Config(enabled=True, timezone="UTC", notify_on_success=False,
                             target_ssid="Office", wifi_poll_seconds=20)
        self.now = datetime(2026, 12, 14, 7, 0, tzinfo=timezone.utc)
        self.db = root / "state.sqlite3"
        self.store = StateStore(self.db)
        self.addCleanup(self.store.close)
        self.entries = []
        self.exits = []
        self.history = []
        self.office = False
        self.idle = 0
        self.lose_entry = False
        for name, value in (("STATE_DB", self.db), ("PAUSE_FILE", root / "pause"),
                            ("LOGIN_REQUIRED", root / "login"), ("STOP", False)):
            self.override(patch.object(main, name, value))
        self.override(patch.object(main, "notify"))
        self.override(patch.object(main, "now_in", side_effect=lambda config: self.now))
        self.override(patch.object(main.time, "monotonic", side_effect=lambda: self.now.timestamp()))
        self.override(patch.object(main, "current_network", side_effect=lambda:
                            NetworkIdentity("Office" if self.office else None, None)))
        self.override(patch("propertime_wifi.remote.idle_seconds", side_effect=lambda: self.idle))
        self.browser = self.override(patch.object(main, "ProperTimeSite"))
        self.site = self.browser.return_value.__enter__.return_value
        self.site.daily_punches.side_effect = lambda: DailyPunches(self.entries.copy(), self.exits.copy())
        self.site.ensure_entry.side_effect = self.first_entry
        self.site.add_entry.side_effect = self.additional_entry
        self.site.replace_exit_and_task.side_effect = self.exit

    def override(self, patcher):
        value = patcher.start()
        self.addCleanup(patcher.stop)
        return value

    @property
    def day(self):
        return self.store.get_day(self.now.date().isoformat())

    @property
    def clock(self):
        return self.now.strftime("%H:%M")

    def first_entry(self, recorded, reserve):
        if self.entries:
            return self.entries[0], False
        self.assertTrue(reserve())
        return self.enter(), True

    def additional_entry(self, punches, reserve):
        self.assertEqual(len(punches.entries), len(punches.exits))
        self.assertTrue(reserve(punches.exits[-1]))
        return self.enter()

    def enter(self):
        self.entries.append(self.clock)
        self.history.append(("in", self.clock))
        if self.lose_entry:
            self.lose_entry = False
            raise SiteError("Lost response")
        return self.clock

    def exit(self, entry, now, expect_existing_exit, finalize_only=False):
        self.assertEqual(entry, self.entries[-1])
        if len(self.exits) == len(self.entries):
            self.assertFalse(finalize_only)
            self.assertTrue(expect_existing_exit)
            self.exits.pop()
        self.exits.append(self.clock)
        self.history.append(("out", self.clock))
        return self.clock

    def at(self, clock, office=False, idle=0, days=0):
        hour, minute, second = map(int, (clock + ":00").split(":")[:3])
        return datetime(2026, 12, 14, hour, minute, second, tzinfo=timezone.utc) + timedelta(days=days), office, idle

    def activity(self, start):
        base = self.at(start)[0]
        return [(base + timedelta(seconds=i), False, 0) for i in range(0, 601, 20)]

    def run_polls(self, *samples, errors=0):
        first_log = self.store.connection.execute("SELECT COALESCE(MAX(id), 0) FROM event_log").fetchone()[0]
        points = iter(samples)
        main.STOP = False

        def advance(*args):
            sample = next(points, None)
            if sample is None:
                main.STOP = True
            else:
                self.now, self.office, self.idle = sample

        advance()
        with patch.object(main.time, "sleep", side_effect=advance):
            main.service_loop(self.config)
        # The service catches reporting failures. Fail tests on any unexpected one.
        failures = self.store.connection.execute(
            "SELECT details FROM event_log WHERE level = 'error' AND id > ?", (first_log,)
        ).fetchall()
        self.assertEqual(len(failures), errors, [row[0] for row in failures])

    def test_full_home_day_is_one_pair_despite_lunch_and_evening_input(self):
        self.run_polls(*self.activity("08:02"), self.at("12:30"), self.at("13:09", idle=2340),
                       self.at("13:10"), self.at("14:12"), self.at("17:11:59"),
                       self.at("17:12"), *self.activity("19:00"))
        self.assertEqual(self.history, [("in", "08:12"), ("out", "17:12")])
        self.assertEqual(self.day.session.mode, "done")
        self.assertEqual(self.browser.call_count, 2)

    def test_restart_sleep_and_late_wake_use_live_exit_even_if_still_idle(self):
        self.run_polls(*self.activity("07:50"), self.at("16:30"))
        self.run_polls(self.at("17:23", idle=3200), self.at("20:00"))
        self.assertEqual(self.exits, ["17:23"])
        self.site.replace_exit_and_task.assert_called_once_with(
            "08:00", self.at("17:23")[0], expect_existing_exit=False, finalize_only=True)

    def test_waking_tomorrow_never_closes_yesterday(self):
        self.run_polls(*self.activity("07:50"), self.at("08:00", days=1))
        self.assertEqual(self.history, [("in", "08:00")])
        self.assertIsNone(self.day.entry_time)

    def test_morning_train_short_idle_office_delay_restart_and_return(self):
        self.run_polls(*self.activity("07:20"), self.at("08:15"),
                       self.at("08:20", True, 300))
        self.assertEqual(self.day.session.mode, "waiting")
        self.run_polls(self.at("08:29:59", True))
        self.assertEqual(self.entries, ["07:30"])
        self.run_polls(self.at("08:30", True), self.at("13:30", True))
        self.assertEqual(self.day.active_entry_time, "08:30")
        self.assertIsNone(self.day.latest_exit_time)
        self.run_polls(self.at("14:30", True), self.at("14:45", True), self.at("16:15", True),
                       self.at("16:16"), self.at("16:18"), *self.activity("16:35"),
                       self.at("16:55"), self.at("17:00"), self.at("17:14:59", idle=899))
        self.assertEqual(self.day.session.mode, "return")
        self.run_polls(self.at("17:15", idle=900), *self.activity("18:00"))
        self.assertEqual(self.entries, ["07:30", "08:30", "16:45"])
        self.assertEqual(self.exits, ["08:20", "16:15", "17:15"])
        self.assertEqual(self.day.session.mode, "done")
        self.assertEqual(self.site.add_entry.call_count, 2)

    def test_disconnect_during_delay_cancels_pending_entry(self):
        self.run_polls(*self.activity("07:20"), self.at("08:20", True), self.at("08:25"))
        self.assertEqual(self.day.session.mode, "cancelled")
        self.run_polls(self.at("08:31"), self.at("09:00"))
        self.assertEqual(self.entries, ["07:30"])
        self.run_polls(self.at("09:10", True))
        self.assertEqual(self.entries, ["07:30", "09:10"])

    def test_ordinary_office_and_brief_wifi_dropout(self):
        self.run_polls(self.at("08:30", True), self.at("09:00"), self.at("09:01:59", True),
                       self.at("14:29:59", True), self.at("14:30", True), self.at("14:45", True))
        self.assertEqual(self.history, [("in", "08:30"), ("out", "14:30"), ("out", "14:45")])
        self.assertEqual(self.exits, ["14:45"])

    def test_short_office_day_closes_before_return_and_wake_finishes_return(self):
        self.run_polls(self.at("08:30", True), self.at("12:00"), self.at("12:02"),
                       *self.activity("12:20"), self.at("12:40"), self.at("12:45"))
        self.run_polls(self.at("13:05", idle=0))
        self.assertEqual(self.entries, ["08:30", "12:30"])
        self.assertEqual(self.exits, ["12:02", "13:05"])

    def test_disabled_weekend_short_activity_and_pause_never_punch(self):
        self.config = replace(self.config, remote_enabled=False)
        self.run_polls(*self.activity("07:00"))
        self.config = replace(self.config, remote_enabled=True)
        self.run_polls(*self.activity("08:00")[:-1], self.at("09:00"),
                       *[(t + timedelta(days=4), o, i) for t, o, i in self.activity("10:00")])
        main.PAUSE_FILE.write_text("2026-12-14")
        self.run_polls(*self.activity("09:00"), self.at("10:00", True))
        self.browser.assert_not_called()

    def test_manual_exit_is_final_even_on_reconnect(self):
        self.run_polls(*self.activity("07:50"))
        self.now = self.at("12:00")[0]
        main.manual_exit(self.config, self.store)
        self.run_polls(self.at("12:01", True), self.at("17:00", True))
        self.assertEqual(self.history, [("in", "08:00"), ("out", "12:00")])

    def test_configuration_overrides_and_pause_at_exit(self):
        self.config = replace(self.config, remote_hours=8, remote_activity_minutes=5)
        self.run_polls(*self.activity("08:00"))
        main.PAUSE_FILE.write_text(self.day.work_date)
        self.run_polls(self.at("16:05"))
        self.assertEqual(self.history, [("in", "08:05")])
        main.PAUSE_FILE.unlink()
        self.run_polls(self.at("16:10"))
        self.assertEqual(self.exits, ["16:10"])

    def test_lost_remote_entry_response_survives_restart_and_office_arrival(self):
        self.lose_entry = True
        with self.assertLogs(level="ERROR"):
            self.run_polls(*self.activity("07:20"), errors=1)
        self.assertEqual(self.day.session.mode, "opening_remote")
        self.run_polls(self.at("08:00", True), self.at("08:00:20", True))
        self.assertEqual(self.history, [("in", "07:30"), ("out", "08:00")])
        self.assertEqual(self.day.session.mode, "waiting")

    def test_lost_office_entry_response_is_verified_without_a_second_click(self):
        self.run_polls(*self.activity("07:20"), self.at("08:00", True))
        self.lose_entry = True
        with self.assertLogs(level="ERROR"):
            self.run_polls(self.at("08:10", True), errors=1)
        self.run_polls(self.at("08:12", True))
        self.assertEqual(self.day.session.mode, "office")
        self.assertEqual(self.entries, ["07:30", "08:10"])
        self.site.add_entry.assert_called_once()

    def test_offline_at_nine_hours_retries_in_real_time(self):
        self.run_polls(*self.activity("07:50"))
        self.site.open_today.side_effect = [SiteError("Offline"), None]
        with self.assertLogs(level="ERROR"):
            self.run_polls(self.at("17:00"), self.at("17:00:20"), self.at("17:03"), errors=1)
        self.assertEqual(self.exits, ["17:03"])

    def test_different_website_exit_blocks_the_office_punch(self):
        self.run_polls(*self.activity("07:20"), self.at("08:20", True))
        self.exits[0] = "08:21"
        with self.assertLogs(level="ERROR"):
            self.run_polls(self.at("08:30", True), errors=1)
        self.site.add_entry.assert_not_called()
        self.assertEqual(self.day.session.mode, "waiting")

    def test_completed_website_day_is_preserved(self):
        self.entries.append("07:00")
        self.exits.append("08:15")
        self.run_polls(*self.activity("09:00"), self.at("10:00", True))
        self.assertEqual(self.history, [])
        self.assertEqual(self.day.session.mode, "done")

    def test_wifi_changes_during_office_page_load_cancel_entry_before_reservation(self):
        self.run_polls(*self.activity("07:20"), self.at("08:00", True))
        self.site.open_today.side_effect = lambda: setattr(self, "office", False)
        self.run_polls(self.at("08:10", True), self.at("08:11"))
        self.assertEqual(self.entries, ["07:30"])
        self.assertEqual(self.day.session.mode, "cancelled")
        self.assertTrue(self.store.reserve_additional_entry(self.day.work_date, "08:00"))

    def test_same_minute_arrival_waits_for_a_valid_exit_then_uses_custom_gap(self):
        self.config = replace(self.config, office_delay_minutes=5)
        self.run_polls(*self.activity("07:20"), self.at("07:30:20", True),
                       self.at("07:31", True), self.at("07:35:59", True))
        self.assertEqual(self.history, [("in", "07:30"), ("out", "07:31")])
        self.run_polls(self.at("07:36", True))
        self.assertEqual(self.entries, ["07:30", "07:36"])

    def test_pause_during_remote_entry_lookup_does_not_consume_reservation(self):
        self.site.open_today.side_effect = lambda: main.PAUSE_FILE.write_text(self.day.work_date)
        self.run_polls(*self.activity("07:20"))
        self.assertEqual(self.history, [])
        self.assertTrue(self.store.reserve_entry(self.day.work_date))

    def test_first_remote_entry_must_fit_on_the_same_reporting_day(self):
        self.run_polls(*self.activity("05:30"), *self.activity("15:00"))
        self.browser.assert_not_called()

    def test_explicit_start_away_from_office_is_consumed_once(self):
        request = self.day.work_date + "/start-remote"
        self.config = replace(self.config, start_request=request)
        self.run_polls(*self.activity("07:20"))
        self.assertFalse(self.store.start_pending(request, self.day.work_date))
        self.run_polls(self.at("08:00", True), self.at("08:10", True), self.at("14:10", True))
        self.run_polls(self.at("14:11", True))
        self.assertEqual(self.entries, ["07:30", "08:10"])
        self.assertEqual(self.exits, ["08:00", "14:10"])
