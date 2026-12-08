from datetime import datetime, timezone
from unittest.mock import patch
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from propertime_wifi.config import Config, ConfigError


class SetupConfigTests(unittest.TestCase):
    def test_new_setup_allows_sign_in_and_requires_assignment_before_reporting(self):
        template = Path(__file__).resolve().parents[1] / "config.example.json"
        raw = json.loads(template.read_text())
        raw["target_network_id"] = "fixture-network"
        with TemporaryDirectory() as directory:
            path = Path(directory) / "config.json"
            path.write_text(json.dumps(raw))
            setup = Config.load(path, require_assignment=False)
            self.assertEqual((setup.project, setup.task, setup.timezone), ("", "", ""))
            self.assertIsNotNone(setup.reporting_now().utcoffset())
            with self.assertRaisesRegex(ConfigError, "project and task"):
                Config.load(path)
            raw.update(project="Example project", task="Sample task", timezone="UTC")
            path.write_text(json.dumps(raw))
            saved = Config.load(path)
            self.assertEqual((saved.project, saved.task, saved.timezone),
                             ("Example project", "Sample task", "UTC"))

    def test_local_zone_preserves_daylight_saving_rules_and_falls_back_to_utc(self):
        with TemporaryDirectory() as directory:
            local = Path(directory) / "localtime"
            local.symlink_to(Path("/usr/share/zoneinfo/America/New_York"))
            with patch("propertime_wifi.config.LOCALTIME", local):
                config = Config(enabled=False)
                zone = config.reporting_timezone
                self.assertEqual(str(zone), "America/New_York")
                self.assertNotEqual(datetime(2026, 1, 1, tzinfo=zone).utcoffset(),
                                    datetime(2026, 7, 1, tzinfo=zone).utcoffset())
                local.unlink()
                self.assertIs(config.reporting_timezone, timezone.utc)
                self.assertIs(config.reporting_now().tzinfo, timezone.utc)
                self.assertEqual(str(Config(enabled=False, timezone="Asia/Tokyo").reporting_timezone),
                                 "Asia/Tokyo")
