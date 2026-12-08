from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

from propertime_wifi.config import Config
from propertime_wifi.site import ProperTimeSite, SiteError
from propertime_wifi.state import StateStore


class ReconnectTests(unittest.TestCase):
    def setUp(self):
        self.site = Mock(spec=ProperTimeSite)
        self.site.config = Config(enabled=True)
        self.site._page.return_value.locator.return_value.count.return_value = 0
        self.site.read_time.return_value = None
        self.reserve = Mock(return_value=True)

    def reconcile(self, recorded=None):
        return ProperTimeSite.ensure_entry(self.site, recorded, self.reserve)

    def test_existing_manual_or_local_entry(self):
        self.site.entry_field.return_value = "09:00"
        for saved in (None, "9:00"):
            self.assertEqual(self.reconcile(saved), ("09:00", False))
        self.reserve.assert_not_called()
        self.site._action_locator.assert_not_called()

    def test_unreadable_conflicting_or_already_saved(self):
        for field, saved in ((None, None), ("", "09:00"), (None, "09:00"), ("10:15", "09:00")):
            self.site.entry_field.return_value = field
            with self.assertRaises(SiteError):
                self.reconcile(saved)
        self.site._action_locator.assert_not_called()
        self.reserve.assert_not_called()

    def test_uncertain_punch_is_not_replayed_after_restart(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "audit.db"
            day = "2026-11-24"
            store = StateStore(path)
            self.reserve = lambda: store.reserve_entry(day)
            self.site.entry_field.return_value = ""
            with self.assertRaisesRegex(SiteError, "unconfirmed"):
                self.reconcile()
            store.close()
            store = StateStore(path)
            with self.assertRaisesRegex(SiteError, "already attempted"):
                self.reconcile()
            self.site._action_locator.return_value.click.assert_called_once()
            self.assertTrue(store.reserve_entry("2026-11-25"))
            store.close()

    def test_first_punch_uses_confirmed_website_time(self):
        self.site.entry_field.side_effect = ["", "09:01"]
        self.assertEqual(self.reconcile(), ("09:01", True))
        self.site._action_locator.return_value.click.assert_called_once()
