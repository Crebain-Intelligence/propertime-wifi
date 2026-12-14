from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from unittest.mock import Mock, patch
import unittest

from playwright.sync_api import TimeoutError as PlaywrightTimeout, sync_playwright
from propertime_wifi.config import Config
from propertime_wifi import main
from propertime_wifi.site import ProperTimeSite, SiteError


class AttendanceFixture(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path.partition("?")[0] == "/signin":
            self.send_response(302)
            self.send_header("Set-Cookie", "attendance=fixture; Path=/; HttpOnly")
            self.send_header("Location", "/")
        elif self.path == "/UserLogin.aspx":
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            if getattr(self.server, "prefilled", False):
                self.wfile.write(b'<form action="/signin"><input id="ctl00_Content2_txtUsername" value="fixture">'
                                 b'<input id="ctl00_Content2_txtPassword" type=password value="fixture">'
                                 b'<input type=submit id="ctl00_Content2_btnEntry"></form>')
            else:
                self.wfile.write(b"<input type=password>")
            return
        elif "attendance=fixture" in self.headers.get("Cookie", "") and self.server.session_valid:
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(('<a href="/logout">יציאה</a><div id="currentDayDescription"><span>היום</span></div>'
                              '<div id="punchToolbar"><div id="punchInNow">\n כניסה\n </div>'
                              '<div id="punchOutNow">\n יציאה\n </div></div><input hidden type=password>').encode())
            return
        else:
            self.send_response(302)
            self.send_header("Location", "/UserLogin.aspx")
        self.end_headers()

    def log_message(self, *args):
        pass


class LoginSessionTests(unittest.TestCase):
    def test_service_yields_browser_to_setup_and_reacquires_after_close(self):
        with TemporaryDirectory() as tmp, patch.object(main, "STATE_DB", Path(tmp) / "audit.db"):
            with main.browser_access() as setup:
                self.assertTrue(setup)
                with main.browser_access(wait=False) as service:
                    self.assertFalse(service)
            with main.browser_access(wait=False) as service:
                self.assertTrue(service)

    def test_session_survives_closing_login_window_but_respects_server_expiry(self):
        with sync_playwright() as pw:
            if not Path(pw.chromium.executable_path).exists():
                self.skipTest("Install Playwright Chromium for browser integration tests")
        server = ThreadingHTTPServer(("127.0.0.1", 0), AttendanceFixture)
        server.session_valid = True
        Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        url = f"http://127.0.0.1:{server.server_port}/"
        config = Config(enabled=False, headless=True, propertime_url=url)
        with TemporaryDirectory() as tmp:
            args = (config, Path(tmp) / "profile", Path(tmp) / "diagnostics")
            with ProperTimeSite(*args) as browser:
                browser.page.goto(url)
                self.assertFalse(browser.reporting_screen_visible())
                browser.page.goto(url + "signin")
                self.assertTrue(browser.reporting_screen_visible())
                browser.remember_session()
                self.assertEqual(browser.session_file.stat().st_mode & 0o777, 0o600)
            with ProperTimeSite(*args) as browser:
                browser.context.clear_cookies()
                browser.check_reporting_page()
                self.assertEqual(browser._action_locator("exit").get_attribute("id"), "punchOutNow")
                server.session_valid = False
                with self.assertRaisesRegex(SiteError, "fresh sign-in"):
                    browser.check_reporting_page()
                server.session_valid = True
                server.prefilled = True
                browser.context.clear_cookies()
                browser.session_file.unlink()
                browser.check_reporting_page()
                self.assertTrue(browser.reporting_screen_visible())
                self.assertTrue(browser.session_file.is_file())


class ReportingNavigationTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.site = ProperTimeSite(Config(enabled=False), Path(tmp.name), Path(tmp.name))
        self.site.page = Mock()
        self.site._at_login = Mock(return_value=False)
        self.site._daily_toolbar_on_today = Mock(return_value=True)

    def test_slow_page_retries_navigation_once(self):
        goto = self.site.page.goto
        goto.side_effect = [PlaywrightTimeout("Page.goto timeout"), None]
        self.site.open_today()
        self.assertEqual([call.kwargs["timeout"] for call in goto.call_args_list], [15000, 30000])

    def test_persistent_timeout_explains_failure_before_punching(self):
        self.site.page.goto.side_effect = PlaywrightTimeout("Page.goto timeout")
        with self.assertRaisesRegex(SiteError, "timed out loading the reporting page twice"):
            self.site.open_today()
        self.assertEqual(self.site.page.goto.call_count, 2)
        self.site._daily_toolbar_on_today.assert_not_called()
