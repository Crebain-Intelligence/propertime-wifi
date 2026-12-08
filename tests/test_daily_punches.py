from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

from playwright.sync_api import sync_playwright

from propertime_wifi.config import Config
from propertime_wifi.site import ProperTimeSite, SiteError


class DailyPunchTests(unittest.TestCase):
    def test_waits_for_todays_history_before_deciding_whether_to_enter(self):
        with sync_playwright() as pw:
            if not Path(pw.chromium.executable_path).exists():
                self.skipTest("Install Playwright Chromium for browser integration tests")
        config = Config(enabled=True, headless=True)
        today = config.reporting_now().strftime("%d/%m/%Y")
        with TemporaryDirectory() as tmp, ProperTimeSite(config, Path(tmp) / "profile", Path(tmp)) as site:
            page = site.page
            page.set_content(f"""
                <input type="hidden" id="currentDate" value="{today}">
                <div id="punchesSection"><div class="punches">אין מידע</div></div>
                <div id="punchToolbar"><button id="punchInNow">Enter</button></div>
                <script>
                    window.msg_NoInformation = 'אין מידע';
                    function render(rows) {{
                        window.punchRecords = rows;
                        document.querySelector('.punches').innerHTML = rows.map(([kind, time]) =>
                            '<div class="punch-wrapper punch-' + kind + '"><input disabled ' +
                            'class="punch-input" value="' + time + '"></div>').join('') || msg_NoInformation;
                    }}
                    setTimeout(() => render([['in','07:43'],['out','09:06'],['in','10:07']]), 350);
                    document.querySelector('button').onclick = () => render([['in','10:15']]);
                </script>
            """)
            reserve = Mock(return_value=True)
            self.assertEqual(site.ensure_entry(None, reserve), ("07:43", False))
            self.assertEqual(site.read_time("exit_time", ()), "09:06")
            reserve.assert_not_called()

            page.evaluate("render([])")
            self.assertEqual(site.ensure_entry(None, reserve), ("10:15", True))
            reserve.assert_called_once()

            page.set_default_timeout(250)
            for invalid in ("document.querySelector('#currentDate').value = '01/01/2000'",
                            "document.querySelector('.punches').textContent = 'Loading…'"):
                page.evaluate("document.querySelector('#currentDate').value = " + repr(today))
                page.evaluate(invalid)
                with self.assertRaises(SiteError):
                    site.ensure_entry(None, reserve)
            reserve.assert_called_once()
