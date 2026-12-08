from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from playwright.sync_api import sync_playwright
from propertime_wifi.config import Config
from propertime_wifi.site import ProperTimeSite


class TranslatedRowTests(unittest.TestCase):
    def test_new_line_adds_and_replaces_only_the_selected_assignment(self):
        with sync_playwright() as pw:
            if not Path(pw.chromium.executable_path).exists():
                self.skipTest("Install Playwright Chromium for browser integration tests")
        config = Config(enabled=False, headless=True, project="example project", task="sample task")
        with TemporaryDirectory() as tmp, ProperTimeSite(config, Path(tmp) / "profile", Path(tmp)) as site:
            page = site.page
            page.route("https://fixture.test/", lambda r: r.fulfill(body="<html></html>", content_type="text/html"))
            page.route("**/api/daily/save-changes", lambda r: r.fulfill(json={"has_error": False}))
            page.goto("https://fixture.test/")
            for language, new, save in (("he", "הוסף שורה", "שמור"), ("en", "New line", "Save"),
                                        ("ro", "Linie nouă", "Salvează")):
                with self.subTest(language=language):
                    page.set_content(f"""
                        <div id="punchToolbar">⌚</div><input id="currentDate" value="unformatted">
                        <div id="currentDayDescription">📅</div><div id="rows"></div>
                        <input type=button value="{new}" onclick="AddNewRow();">
                        <input type=button value="{save}" onclick="SaveChanges();">
                        <template><div class="row">
                            <input class="start timeField"><input class="end timeField">
                            <select class="projects" style="display:none" onchange="loadTasks(this)">
                                <option>Another project</option><option>Example Project</option></select>
                            <select class="tasks" style="display:none"><option>Other task</option></select>
                            <input type=image onclick="deleteRow(this);">
                        </div></template>
                        <script>
                        window.currentDate = new Date();
                        function append() {{ rows.append(document.querySelector('template').content.cloneNode(true)); }}
                        function AddNewRow() {{ setTimeout(append, 120); }}
                        function loadTasks(p) {{ setTimeout(() => p.parentNode.querySelector('.tasks')
                            .add(new Option('Example Project - Sample Task','dev')), 100); }}
                        function SaveChanges() {{ fetch('/api/daily/save-changes', {{method:'POST'}}); }}
                        function deleteRow(el) {{ el.parentNode.remove(); }}
                        append();
                        </script>""")
                    self.assertTrue(site._daily_toolbar_on_today())
                    site._create_task_row("08:00", "14:15")
                    site._verify_single_task_row()
                    self.assertEqual(site._task_rows().locator(".end").input_value(), "14:15")
                    site._delete_task_row_if_present()
                    self.assertEqual(page.locator("#rows .row").count(), 1)
                    self.assertEqual(page.locator("#rows .projects").input_value(), "Another project")
