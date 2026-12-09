import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from propertime_wifi.site import ProperTimeSite


class BrowserRevisionTests(unittest.TestCase):
    def test_install_missing_chromium_on_first_use_after_update(self):
        with tempfile.TemporaryDirectory() as tmp, patch("propertime_wifi.site.sync_playwright") as playwright, \
                patch("propertime_wifi.site.subprocess.run") as install:
            root = Path(tmp)
            executable = root / "chromium"
            driver = playwright.return_value.start.return_value
            driver.chromium.executable_path = str(executable)
            config = SimpleNamespace(headless=True, reporting_timezone="UTC")
            with ProperTimeSite(config, root / "profile", root / "artifacts"):
                pass
            self.assertEqual(install.call_args.args[0][1:], ["-m", "playwright", "install", "chromium"])
            executable.touch()
            with ProperTimeSite(config, root / "profile", root / "artifacts"):
                pass
            install.assert_called_once()
