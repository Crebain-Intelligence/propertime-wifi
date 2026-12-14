import io
import json
import unittest
from contextlib import redirect_stdout
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from playwright.sync_api import sync_playwright

from propertime_wifi import main
from propertime_wifi.config import Config
from propertime_wifi.site import ProperTimeSite, SignInRequired, SiteError


class AssignmentOptionsTests(unittest.TestCase):
    def test_command_uses_signed_in_browser_before_assignment_exists(self):
        with TemporaryDirectory() as folder, patch.object(main, "configure_logging"), \
                patch.object(main, "browser_access") as lock, patch.object(main, "ProperTimeSite") as site, \
                patch.object(main, "StateStore") as store:
            config = Path(folder) / "config.json"
            config.write_text(json.dumps(dict(enabled=False, target_ssid="office", headless=False)))
            browser = site.return_value.__enter__.return_value
            browser.assignment_options.return_value = [{"project": "Alpha", "tasks": ["בדיקה"]}]
            with patch("sys.argv", ["engine", "list-assignments", "--config", str(config)]):
                output = io.StringIO()
                with redirect_stdout(output):
                    self.assertEqual(main.main(), 0)
                self.assertEqual(json.loads(output.getvalue()), browser.assignment_options.return_value)
                self.assertTrue(site.call_args.args[0].headless)
                lock.assert_called_once()
                browser.check_reporting_page.assert_called_once()
                browser.check_reporting_page.side_effect = SignInRequired("Please sign in again.")
                output = io.StringIO()
                with redirect_stdout(output):
                    self.assertEqual(main.main(), 2)
                self.assertIn("sign in again", output.getvalue())
                browser.assignment_options.assert_called_once()
                store.assert_not_called()

    def test_dependent_menus_leave_empty_and_populated_days_untouched(self):
        with sync_playwright() as pw:
            if not Path(pw.chromium.executable_path).exists():
                self.skipTest("Install Playwright Chromium for browser integration tests")
        config = Config(enabled=False)
        with TemporaryDirectory() as tmp, ProperTimeSite(config, Path(tmp) / "profile", Path(tmp)) as site:
            page = site.page
            page.set_content("""
                <div id="rows"></div>
                <button onclick="window.changed=true">Add row</button>
                <script>
                setTimeout(() => window.ClientsProjectsTasks = {Clients: [], Projects: [], Tasks: []}, 100);
                function populateClients(clients) {
                    clients.add(new Option('Choose client', '-1'));
                    clients.add(new Option('North', '1'));
                    populateProjects(clients.parentNode.querySelector('.projects'));
                }
                function populateProjects(projects) {
                    const prefix = projects.parentNode.querySelector('.clients').value === '-1' ? 'North - ' : '';
                    projects.innerHTML = '<option value="-1">Choose project</option><option disabled>Hidden</option>';
                    projects.add(new Option(prefix + 'Alpha', 'a'));
                    projects.add(new Option(prefix + 'Beta', 'b'));
                    projects.add(new Option(prefix + 'Gamma', 'c'));
                }
                function populateTasks(tasks) {
                    const project = tasks.parentNode.querySelector('.projects').value;
                    tasks.innerHTML = '<option value="-1">Choose task</option><option value="">Placeholder</option>';
                    if (project === 'a') tasks.add(new Option(' בדיקה ', '1'));
                    if (project !== 'c') tasks.add(new Option('Shared', '2'));
                }
                </script>
            """)
            for populated in (False, True):
                with self.subTest(populated=populated):
                    if populated:
                        page.evaluate("""() => rows.innerHTML =
                            '<div class="row"><select class="projects"><option>Saved</option></select></div>'""")
                    before = page.locator("body").inner_html()
                    site.config = replace(config, client="north" if populated else "")
                    prefix = "" if populated else "North - "
                    self.assertEqual(site.assignment_options(), [
                        {"project": prefix + "Alpha", "tasks": ["בדיקה", "Shared"]},
                        {"project": prefix + "Beta", "tasks": ["Shared"]},
                        {"project": prefix + "Gamma", "tasks": []},
                    ])
                    self.assertEqual(page.locator("body").inner_html(), before)
                    self.assertFalse(page.evaluate("window.changed"))
            site.config = replace(config, client="Unknown")
            with self.assertRaisesRegex(SiteError, "client"):
                site.assignment_options()
            site.config = config
            page.evaluate("""() => window.populateTasks = tasks => {
                tasks.innerHTML = '<option>A</option><option>a</option>';
            }""")
            with self.assertRaisesRegex(SiteError, "duplicate"):
                site.assignment_options()
            page.evaluate("() => window.populateProjects = () => {}")
            with self.assertRaisesRegex(SiteError, "No projects"):
                site.assignment_options()
