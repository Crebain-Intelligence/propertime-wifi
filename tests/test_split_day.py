from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

from playwright.sync_api import sync_playwright
from propertime_wifi.config import Config
from propertime_wifi.site import DailyPunches, ProperTimeSite, SiteError


class SplitDayTests(unittest.TestCase):
    def test_pair_complete_and_open_intervals(self):
        punches = DailyPunches(["10:07", "07:43"], ["09:06"])
        self.assertEqual(punches.intervals(), [("07:43", "09:06"), ("10:07", None)])
        for invalid in (DailyPunches(["07:43", "10:07"], ["13:43"]),
                        DailyPunches([], ["07:30"]),
                        DailyPunches(["07:43"], ["07:30", "07:43"]),
                        DailyPunches(["07:43"], ["07:30", "09:00", "10:00"])):
            with self.assertRaises(SiteError):
                invalid.intervals()

    def test_add_entry_opens_a_new_interval_after_a_complete_pair(self):
        site = Mock(spec=ProperTimeSite)
        before = DailyPunches(["07:43"], ["09:06"])
        site.daily_punches.return_value = DailyPunches(["07:43", "10:07"], ["09:06"])
        reserve = Mock(return_value=True)

        result = ProperTimeSite.add_entry(site, before, reserve)

        self.assertEqual(result, "10:07")
        reserve.assert_called_once_with("09:06")
        site._action_locator.assert_called_once_with("enter")
        site._action_locator.return_value.click.assert_called_once()

    def test_add_entry_rejects_an_already_open_interval(self):
        site = Mock(spec=ProperTimeSite)
        reserve = Mock(return_value=True)

        with self.assertRaisesRegex(SiteError, "still open"):
            ProperTimeSite.add_entry(
                site, DailyPunches(["07:43", "10:07"], ["09:06"]), reserve
            )

        reserve.assert_not_called()
        site._action_locator.assert_not_called()

    def test_row_only_retry_then_refresh_preserves_first_interval(self):
        with sync_playwright() as pw:
            if not Path(pw.chromium.executable_path).exists():
                self.skipTest("Requires Playwright Chromium")
        config = Config(enabled=False, headless=True, project="example project", task="sample task")
        with TemporaryDirectory() as tmp, ProperTimeSite(config, Path(tmp) / "profile", Path(tmp)) as site:
            page = site.page
            page.route("https://fixture.test/", lambda r: r.fulfill(content_type="text/html", body="<html></html>"))
            page.route("**/api/daily/save-changes", lambda r: r.fulfill(json={"has_error": False}))
            page.goto("https://fixture.test/")
            page.set_content("""
                <style>.punch-wrapper { width: 80px; height: 25px; }
                .punch-delete-button { display:none; position:relative; width:0; height:0; }
                .punch-wrapper:hover .punch-delete-button { display:block; }
                .delete-icon { position:absolute; width:20px; height:20px; }</style>
                <div id="punchToolbar"><button id="punchOutNow" onclick="addExit()">Out</button></div>
                <input id="currentDate" hidden><div id="punchesSection"><div class="punches"></div></div>
                <div id="rows"></div>
                <input type=button onclick="AddNewRow();" value="+">
                <input type=button onclick="SaveChanges();" value="Save">
                <template><div class="row"><select class="projects"><option>Example Project</option></select>
                    <select class="tasks"><option>Sample Task</option></select>
                    <input class="start timeField"><input class="end timeField">
                    <input type=image onclick="deleteRow(this);"></div></template>
                <script>
                window.currentDate = new Date();
                window.shouldDeletePunchMessage = 'Delete this punch?';
                let punches = [['in','07:43'],['out','09:06'],['in','10:07'],['out','13:43']];
                window.punchCount = 0;
                function render() {
                    window.punchRecords = punches;
                    document.querySelector('.punches').innerHTML = punches.map(([kind,time]) =>
                        '<div class="punch-wrapper punch-'+kind+' editable">' +
                        '<div class="punch-delete-button" onclick="removeExit(this)"><img class="delete-icon"></div>' +
                        '<input type=hidden class="initialPunchTime" value="'+time+'">' +
                        '<input class="punch-input" value="'+time+'"></div>').join('');
                }
                function removeExit(el) {
                    if (confirm(shouldDeletePunchMessage)) {
                        const time = el.parentElement.querySelector('.punch-input').value;
                        punches = punches.filter(([k,t]) => t!==time); render();
                    }
                }
                function addExit() { punchCount++; punches.push(['out','13:58']); render(); }
                function AddNewRow() { rows.append(document.querySelector('template').content.cloneNode(true)); }
                function deleteRow(el) { el.parentNode.remove(); }
                function SaveChanges() { fetch('/api/daily/save-changes', {method:'POST'}); }
                render();</script>""")
            self.assertEqual(site.replace_exit_and_task("07:43", datetime.now(), False), "13:43")
            self.assertEqual(page.evaluate("punchCount"), 0)
            self.assertTrue(site._interval_row("07:43", "09:06"))
            self.assertTrue(site._interval_row("10:07", "13:43"))
            first = site._interval_row("07:43", "09:06").element_handle()
            self.assertEqual(site.replace_exit_and_task("07:43", datetime.now(), True), "13:58")
            self.assertEqual(page.evaluate("punchCount"), 1)
            self.assertTrue(first.evaluate("el => el.isConnected"))
            self.assertTrue(site._interval_row("10:07", "13:58"))
            self.assertEqual(site._task_rows().count(), 2)
            self.assertEqual(site.daily_punches().exits, ["09:06", "13:58"])

            # A retry after a successful remote exit must never refresh that exit.
            with self.assertRaisesRegex(SiteError, "active entry changed"):
                site.replace_exit_and_task("07:43", datetime.now(), False, finalize_only=True)
            self.assertEqual(site.replace_exit_and_task(
                "10:07", datetime.now(), False, finalize_only=True), "13:58")
            self.assertEqual(page.evaluate("punchCount"), 1)
            self.assertEqual(site._task_rows().count(), 2)

            # Finish a third (return trip) interval without touching either earlier pair.
            page.evaluate("""() => {
                punches.push(['in','15:00']);
                window.addExit = () => { punchCount++; punches.push(['out','15:45']); render(); };
                render();
            }""")
            self.assertEqual(site.replace_exit_and_task(
                "15:00", datetime.now(), False, finalize_only=True), "15:45")
            self.assertEqual(site.daily_punches().intervals(),
                             [("07:43", "09:06"), ("10:07", "13:58"), ("15:00", "15:45")])
            self.assertEqual(site._task_rows().count(), 3)
            self.assertTrue(first.evaluate("el => el.isConnected"))
            self.assertTrue(site._interval_row("15:00", "15:45"))

            page.evaluate("""() => {
                window.addExit = () => { punchCount++; punches.push(['out','13:58']); render(); };
                rows.replaceChildren();
                punches = [['out','07:10'], ['out','08:30'], ['in','08:50']];
                render();
            }""")
            self.assertIsNone(site.read_time("exit_time", ()))
            self.assertEqual(site.replace_exit_and_task("08:50", datetime.now(), False), "13:58")
            self.assertEqual(site.daily_punches().exits, ["07:10", "08:30", "13:58"])
            self.assertEqual(site.replace_exit_and_task("08:50", datetime.now(), True), "13:58")
            self.assertEqual(site.daily_punches().exits, ["07:10", "08:30", "13:58"])
            self.assertTrue(site._interval_row("08:50", "13:58"))
            self.assertEqual(site._task_rows().count(), 1)
