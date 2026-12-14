from __future__ import annotations

import json
import logging
import os
import re
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Callable, Iterable, List, NamedTuple, Optional, Tuple, TypedDict
from urllib.parse import urljoin, urlsplit

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import BrowserContext, Locator, Page, Playwright, TimeoutError as PlaywrightTimeout, sync_playwright

from .config import Config


class SiteError(RuntimeError):
    pass


class SignInRequired(SiteError):
    pass


class ProjectOptions(TypedDict):
    project: str
    tasks: List[str]


class DailyPunches(NamedTuple):
    entries: List[str]
    exits: List[str]

    @property
    def interval_exits(self) -> List[str]:
        # An exit before the first entry cannot close any of today's visible
        # intervals. Keep it in exits for verification of all untouched punches.
        if not self.entries:
            return []
        first_entry = min(self.entries)
        return [end for end in self.exits if end >= first_entry]

    def intervals(self) -> List[Tuple[str, Optional[str]]]:
        entries, exits = sorted(self.entries), sorted(self.interval_exits)
        if not entries or len(entries) - len(exits) not in (0, 1):
            raise SiteError("Cannot pair today's entries and exits. Review the punches in ProperTime.")
        intervals = []
        for index, start in enumerate(entries):
            end = exits[index] if index < len(exits) else None
            if end is not None and (end <= start or (index + 1 < len(entries) and end > entries[index + 1])):
                raise SiteError("Today's punch intervals overlap or have no duration. Review them in ProperTime.")
            intervals.append((start, end))
        return intervals


TEXT = {
    "today": [r"^Today$", r"^היום$"],
    "enter": [r"^(?:Enter|Punch\s*In|IN)$", r"כניסה"],
    "exit": [r"^(?:Exit|Punch\s*Out|OUT)$", r"יציאה"],
    "add_row": [r"Add\s*(?:a\s*)?row", r"הוס(?:ף|פת)\s*שורה"],
    "save": [r"Save\s*(?:changes)?", r"שמור\s*שינויים", r"^שמור$"],
}


# ProperTime stores the selected day as a local Date. The hidden date field is a
# fallback for layouts without that object. Never parse a translated day caption.
SELECTED_DAY_JS = """() => {
    const d = window.currentDate;
    if (d instanceof Date && Number.isFinite(d.getTime())) {
        return [String(d.getDate()).padStart(2, '0'), String(d.getMonth()+1).padStart(2, '0'),
                d.getFullYear()].join('/');
    }
    return document.querySelector('#currentDate')?.value;
}"""


class ProperTimeSite:
    def __init__(self, config: Config, profile_dir: Path, artifacts_dir: Path):
        self.config = config
        self.profile_dir = profile_dir
        self.artifacts_dir = artifacts_dir
        self.artifacts_dir.mkdir(parents=True, exist_ok=True)
        self._playwright: Optional[Playwright] = None
        self.context: Optional[BrowserContext] = None
        self.page: Optional[Page] = None

    def __enter__(self) -> "ProperTimeSite":
        self._playwright = sync_playwright().start()
        try:
            if not Path(self._playwright.chromium.executable_path).is_file():
                # A Sparkle update may have bundled a newer Chromium revision.
                subprocess.run([sys.executable, "-m", "playwright", "install", "chromium"],
                               check=True, timeout=600, env=dict(os.environ, PLAYWRIGHT_SKIP_BROWSER_GC="1"))
            self.context = self._playwright.chromium.launch_persistent_context(
                str(self.profile_dir),
                headless=self.config.headless,
                channel="chromium",
                viewport={"width": 1440, "height": 1000},
                locale="he-IL",
                timezone_id=str(self.config.reporting_timezone),
            )
            self.page = self.context.pages[0] if self.context.pages else self.context.new_page()
            self.page.set_default_timeout(15_000)
        except Exception:
            self._playwright.stop()
            raise
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        if self.context:
            self.context.close()
        if self._playwright:
            self._playwright.stop()

    def _at_login(self) -> bool:
        return ("userlogin" in urlsplit(self._page().url).path.lower()
                or self._page().locator("input[type=password]:visible").count() > 0)

    def reporting_screen_visible(self) -> bool:
        page = self._page()
        origin = urlsplit(self.config.propertime_url)
        current = urlsplit(page.url)
        if (current.scheme, current.netloc) != (origin.scheme, origin.netloc) or self._at_login():
            return False
        if self._daily_toolbar_on_today():
            return True
        def visible(*labels: str) -> bool:
            return any(item.is_visible() for label in labels
                       for item in page.get_by_text(label, exact=True).all())
        return visible("Today", "היום") and (
            visible("התחלה", "Start") and visible("סיום", "End")
            or self._action_locator("enter", required=False) is not None
        )

    def _daily_toolbar_on_today(self) -> bool:
        page = self._page()
        if page.locator("#currentDate").count():
            expected = self.config.reporting_now().strftime("%d/%m/%Y")
            return page.locator("#punchToolbar").is_visible() and page.evaluate(SELECTED_DAY_JS) == expected
        day = page.locator("#currentDayDescription")
        return (day.count() == 1 and day.is_visible()
                and day.inner_text().strip().casefold() in ("today", "היום")
                and page.locator("#punchToolbar").is_visible())

    @property
    def session_file(self) -> Path:
        return self.profile_dir / "propertime-session.json"

    def remember_session(self) -> None:
        # Chromium can discard session-only cookies at shutdown. Keep only the
        # cookies applicable to the reporting URL, with their original scope and expiry.
        cookies = self.context.cookies([self.config.propertime_url])
        with tempfile.NamedTemporaryFile(mode="w", dir=self.profile_dir, delete=False) as handle:
            try:
                json.dump(cookies, handle)
                handle.flush()
                os.replace(handle.name, self.session_file)
            finally:
                Path(handle.name).unlink(missing_ok=True)

    def _renew_prefilled_login(self) -> bool:
        page = self._page()
        origin = urlsplit(self.config.propertime_url)
        def same_origin(url: str) -> bool:
            target = urlsplit(url)
            return (target.scheme, target.netloc) == (origin.scheme, origin.netloc)

        if not same_origin(page.url) or not urlsplit(page.url).path.lower().endswith("/userlogin.aspx"):
            return False
        submit = page.locator("#ctl00_Content2_btnEntry:visible")
        if submit.count() != 1 or not submit.is_enabled():
            return False
        # The browser keeps the credentials. Inspect only whether both fields are filled.
        action = submit.evaluate("""button => {
            const form = button.form;
            const user = form?.querySelector('#ctl00_Content2_txtUsername');
            const password = form?.querySelector('#ctl00_Content2_txtPassword[type=password]');
            return user?.value && password?.value ? (button.getAttribute('formaction') || form.action) : null;
        }""")
        if not action or not same_origin(urljoin(page.url, action)):
            return False
        submit.click()
        try:
            page.wait_for_url(lambda url: same_origin(url) and "userlogin" not in urlsplit(url).path.lower(),
                              timeout=15_000, wait_until="domcontentloaded")
        except PlaywrightTimeout:
            return False
        return not self._at_login()

    def _load_reporting_page(self) -> None:
        # Only retry navigation. A timed-out punch may already have been accepted.
        for timeout in (15_000, 30_000):
            try:
                response = self._page().goto(
                    self.config.propertime_url, wait_until="domcontentloaded", timeout=timeout
                )
            except PlaywrightTimeout as exc:
                if timeout == 15_000:
                    logging.warning("ProperTime page load timed out. Retrying once.")
                    continue
                raise SiteError(
                    "ProperTime timed out loading the reporting page twice. Check your connection and try again."
                ) from exc
            except PlaywrightError as exc:
                code = re.search(r"net::(ERR_[A-Z0-9_]+)", str(exc))
                reason = f" ({code.group(1)})" if code else ""
                raise SiteError(f"Could not load ProperTime{reason}. Check your connection and try again.") from exc
            if response and response.status >= 400:
                raise SiteError(f"ProperTime returned HTTP {response.status} loading the reporting page.")
            return

    def open_today(self) -> None:
        page = self._page()
        self._load_reporting_page()
        page.wait_for_timeout(1500)
        if self._at_login() and self.session_file.is_file():
            cookies = json.loads(self.session_file.read_text(encoding="utf-8"))
            self.context.add_cookies(cookies)
            self._load_reporting_page()
        if self._at_login():
            if not self._renew_prefilled_login():
                raise SignInRequired("ProperTime needs a fresh sign-in. Open the app and choose Sign In.")
            if self.reporting_screen_visible():
                self.remember_session()
        if self._daily_toolbar_on_today():
            return
        if page.locator("#currentDate").count() and not self.config.selector("today"):
            expected = self.config.reporting_now().strftime("%d/%m/%Y")
            try:
                page.wait_for_function("day => (" + SELECTED_DAY_JS + ")() === day", arg=expected)
            except PlaywrightTimeout as exc:
                raise SiteError("Could not verify today's date on the reporting page.") from exc
            if self._daily_toolbar_on_today():
                return
        today = self._action_locator("today", required=False)
        if today is None and self.reporting_screen_visible():
            label = page.get_by_text(re.compile(r"^(Today|היום)$", re.I))
            if label.count() != 1:
                raise SiteError("Could not uniquely identify Today on the reporting page.")
            today = label
        if today is not None:
            today.click()
            page.wait_for_timeout(1000)
        elif not page.get_by_role("heading", name=re.compile(r"^(Today|היום)$", re.I)).count():
            raise SiteError("Could not verify the Today view. Check the configured ui.today control.")

    def check_reporting_page(self) -> None:
        self.open_today()
        page = self._page()
        if self._at_login():
            raise SiteError("ProperTime needs a fresh sign-in. Sign in again, then rerun the check.")
        if self.reporting_screen_visible():
            return
        heading = page.get_by_role("heading", name=re.compile(r"^(Today|היום)$", re.I))
        if any(item.is_visible() for item in heading.all()):
            return
        for name in ("enter", "exit", "add_row"):
            control = self._action_locator(name, required=False)
            if control is not None and control.is_visible():
                return
        raise SiteError("Reached ProperTime, but could not recognize the reporting page. Check the Today control in Advanced Config.")

    def assignment_options(self) -> List[ProjectOptions]:
        """Read Today's dependent menus without adding a line or touching attendance."""
        page = self._page()
        try:
            # The toolbar can appear before the account's assignment data arrives.
            page.wait_for_function("""() => {
                const data = window.ClientsProjectsTasks;
                return Array.isArray(data?.Clients) && Array.isArray(data.Projects)
                    && Array.isArray(data.Tasks);
            }""")
            # Use ProperTime's own label, sorting, and filtering rules. A detached
            # row also works on empty days when New line could prompt for a punch.
            options = page.evaluate("""client => {
                const row = document.createElement('div');
                row.className = 'row';
                row.innerHTML = `
                    <input class="originalClientId" value="-1"><select class="clients"></select>
                    <input class="originalProjectId" value="-1"><select class="projects"></select>
                    <input class="originalTaskId" value="-1"><select class="tasks"></select>`;
                const [clients, projects, tasks] = row.querySelectorAll('select');
                const choices = select => Array.from(select.options).filter(o =>
                    !o.matches(':disabled') && !o.hidden && o.value && o.value !== '-1' && o.text.trim());
                if (window.defaultTaskTaskId && !window.isFuture) {
                    row.querySelector('.originalClientId').value = window.defaultTaskClientId;
                }
                window.populateClients(clients);
                if (client) {
                    const matches = choices(clients).filter(o => o.text.trim().toLowerCase() === client.toLowerCase());
                    if (matches.length !== 1) return null;
                    clients.selectedIndex = matches[0].index;
                    window.populateProjects(projects);
                }
                return choices(projects).map(option => {
                    projects.selectedIndex = option.index;
                    window.populateTasks(tasks);
                    return {project: option.text.trim(), tasks: choices(tasks).map(o => o.text.trim())};
                });
            }""", self.config.client.strip())
        except PlaywrightError as exc:
            raise SiteError("Could not read the project and task menus. Check Today in ProperTime and retry.") from exc
        if options is None:
            raise SiteError("Check the client name in Advanced Config. ProperTime needs one matching client.")
        if not options:
            raise SiteError("No projects are available in ProperTime today.")
        # Reporting selects by label, so ambiguous names cannot be saved safely.
        def ambiguous(names: List[str]) -> bool:
            return len({name.casefold() for name in names}) != len(names)

        if ambiguous([item["project"] for item in options]) or any(ambiguous(item["tasks"]) for item in options):
            raise SiteError("ProperTime returned duplicate names. Check the client and assignment names.")
        return options

    def daily_punches(self) -> Optional[DailyPunches]:
        page = self._page()
        if not page.locator("#punchesSection").count():
            return None
        # The initial HTML already says "no information". The page sets punchRecords
        # only after loading the day's history. Require the rendered inputs to agree.
        today = self.config.reporting_now().strftime("%d/%m/%Y")
        try:
            result = page.wait_for_function(
                r"""today => {
                    const selectedDay = """ + SELECTED_DAY_JS + r""";
                    const section = document.querySelector("#punchesSection .punches");
                    const history = window.punchRecords;
                    if (!section?.getClientRects().length || !Array.isArray(history) ||
                        selectedDay() !== today) return false;
                    const rows = [...section.querySelectorAll(".punch-wrapper")];
                    if (rows.length !== history.length) return false;
                    if (!rows.length && (!window.msg_NoInformation ||
                        section.innerText.trim() !== window.msg_NoInformation)) return false;
                    const entries = [], exits = [];
                    for (const row of rows) {
                        const time = row.querySelector(".punch-input")?.value;
                        const entry = row.classList.contains("punch-in");
                        if (entry === row.classList.contains("punch-out") ||
                            !/^(?:[01]\d|2[0-3]):[0-5]\d$/.test(time)) return false;
                        (entry ? entries : exits).push(time);
                    }
                    return [entries, exits];
                }""",
                arg=today,
            )
        except PlaywrightTimeout as exc:
            raise SiteError("ProperTime did not finish displaying verifiable punch times for today.") from exc
        try:
            return DailyPunches(*result.json_value())
        finally:
            result.dispose()

    def entry_field(self) -> Optional[str]:
        """Return a normalized time, an explicitly empty field, or unknown (None)."""
        selector = self.config.selector("entry_time")
        page = self._page()
        if selector:
            field = page.locator(selector)
        else:
            punches = self.daily_punches()
            if punches is not None:
                if punches.exits and not punches.entries:
                    raise SiteError("Today has an exit without an entry. Review the attendance record.")
                return min(punches.entries, default="")
            field = page.get_by_label(re.compile(r"^(?:entry(?: time)?|punch in|in|כניסה|שעת כניסה)$", re.I))
        if field.count() == 1 and field.is_visible():
            value = field.evaluate("el => (el.value ?? el.innerText ?? '').trim()")
            if re.fullmatch(r"(?:[01]?\d|2[0-3]):[0-5]\d", value):
                return value.zfill(5)
            if value in ("", "-", "—", "--:--"):
                return ""
        return None

    def ensure_entry(self, recorded: Optional[str], reserve: Callable[[], bool]) -> Tuple[str, bool]:
        field = self.entry_field()
        existing = field if field is not None else self.read_time("entry_time", ("כניסה", "Enter", "IN"))
        if existing:
            existing = existing.zfill(5)
            if recorded and existing != recorded.zfill(5):
                raise SiteError("Today's entry differs from the saved time. Review the attendance record.")
            return existing, False

        if recorded:
            raise SiteError("Today's entry is already saved locally but unreadable on ProperTime. Skipping this update.")
        if field != "":
            raise SiteError("Could not identify an empty entry field on Today. Check ui.entry_time before punching in.")

        button = self._action_locator("enter")
        if not reserve():
            raise SiteError("Today's punch-in was already attempted. Check ProperTime for its result.")
        button.click()
        self._page().wait_for_timeout(1200)
        self._save_if_present()
        if not self.config.selector("entry_time") and self._page().locator("#punchesSection").count():
            self._page().locator("#punchesSection .punch-in .punch-input").first.wait_for()
        confirmed = self.entry_field() or self.read_time("entry_time", ("כניסה", "Enter", "IN"))
        if not confirmed:
            raise SiteError("Punch-in was sent but its time is unconfirmed. Check Today before continuing.")
        return confirmed, True

    def add_entry(
        self, punches: DailyPunches, reserve: Callable[[str], bool]
    ) -> str:
        intervals = punches.intervals()
        if not intervals or intervals[-1][1] is None:
            raise SiteError("The latest entry is still open; close it before adding another entry.")
        previous_exit = intervals[-1][1]
        if not reserve(previous_exit):
            raise SiteError(
                f"A punch-in after the {previous_exit} exit was already attempted. "
                "Check ProperTime for its result."
            )

        self._action_locator("enter").click()
        self._page().wait_for_timeout(1200)
        self._save_if_present()
        updated = self.daily_punches()
        if updated is None:
            raise SiteError("Punch-in was sent but the new interval could not be confirmed.")

        remaining = list(updated.entries)
        for existing in punches.entries:
            try:
                remaining.remove(existing)
            except ValueError as exc:
                raise SiteError("Today's entries changed while adding the new interval.") from exc
        if len(remaining) != 1 or sorted(updated.exits) != sorted(punches.exits):
            raise SiteError("Punch-in was sent but the new interval could not be confirmed.")
        entry_time = remaining[0]
        if updated.intervals()[-1] != (entry_time, None):
            raise SiteError("ProperTime did not retain the new open interval.")
        return entry_time

    def replace_exit_and_task(
        self, entry_time: str, now: datetime, expect_existing_exit: bool, *, finalize_only: bool = False
    ) -> str:
        existing_exit = self.read_time("exit_time", ("יציאה", "Exit", "OUT"))
        if expect_existing_exit and not existing_exit:
            raise SiteError(
                "The audit log expects an existing exit, but it could not be read from Today. "
                "No changes were made; calibrate ui.exit_time."
            )
        punches = self.daily_punches()
        standard_rows = punches is not None and self._page().locator("#rows").count() == 1
        if finalize_only and not standard_rows:
            raise SiteError("Cannot verify the active interval and its task row on this layout.")
        if standard_rows:
            intervals = punches.intervals()
            if finalize_only and intervals[-1][0] != entry_time:
                raise SiteError("The active entry changed before closing the interval.")
            entry_time, existing_exit = intervals[-1]
            latest_repaired = self.reconcile_task_intervals(intervals)
            if existing_exit and (finalize_only or latest_repaired):
                # The exit was already punched. A row-only retry completes this update.
                return existing_exit
        elif punches and (len(punches.entries) > 1 or punches.exits != punches.interval_exits):
            raise SiteError("Cannot safely identify task rows for this punch history on this layout.")

        delete_exit = self._exit_delete_control(existing_exit, punches) if existing_exit else None
        if standard_rows:
            if existing_exit:
                row = self._interval_row(entry_time, existing_exit)
                if row is None:
                    raise SiteError("The task row changed before the exit refresh.")
                self._delete_task_row_if_present(row)
        else:
            self._delete_task_row_if_present()
        if delete_exit is not None:
            self._delete_exit(delete_exit, existing_exit, punches)

        exit_button = self._action_locator("exit")
        exit_button.click()
        self._page().wait_for_timeout(1200)
        self._save_if_present()

        if punches is not None:
            # An older interval can still have an exit while the new punch is saving.
            previous = sorted(punches.exits)
            if existing_exit:
                previous.remove(existing_exit)
            self._page().wait_for_function(
                """previous => {
                    const times = [...document.querySelectorAll("#punchesSection .punch-out .punch-input")]
                        .map(input => input.value).sort();
                    return times.length === previous.length + 1 &&
                        previous.every((value, index) => times[index] === value);
                }""", arg=previous,
            )
        exit_time = self.read_time("exit_time", ("יציאה", "Exit", "OUT"))
        if not exit_time and punches is not None:
            raise SiteError("The new exit time could not be confirmed on Today.")
        if not exit_time:
            exit_time = now.strftime("%H:%M")
        self._create_task_row(entry_time, exit_time)
        if standard_rows:
            if self._interval_row(entry_time, exit_time) is None:
                raise SiteError("ProperTime did not retain the task row for the updated interval.")
        else:
            self._verify_single_task_row()
        return exit_time

    def read_time(self, selector_name: str, labels: Iterable[str]) -> Optional[str]:
        override = self.config.selector(selector_name)
        if override:
            locator = self._page().locator(override).first
            if locator.count():
                match = re.search(r"(?:[01]?\d|2[0-3]):[0-5]\d", locator.inner_text())
                if match:
                    return match.group(0)

        if not override:
            punches = self.daily_punches()
            if punches is not None:
                if selector_name == "entry_time":
                    return min(punches.entries, default=None)
                return max(punches.interval_exits, default=None)

        body = self._page().locator("body").inner_text()
        for label in labels:
            pattern = rf"{re.escape(label)}[^\n\d]{{0,30}}((?:[01]?\d|2[0-3]):[0-5]\d)"
            match = re.search(pattern, body, re.I)
            if match:
                return match.group(1)
        return None

    def screenshot(self, name: str) -> Path:
        path = self.artifacts_dir / f"{datetime.now().strftime('%Y%m%d-%H%M%S')}-{name}.png"
        self._page().screenshot(path=str(path), full_page=True)
        return path

    def dump_diagnostics(self) -> Path:
        page = self._page()
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        text_path = self.artifacts_dir / f"{stamp}-page.txt"
        text_path.write_text(
            f"URL: {page.url}\n\n{page.locator('body').inner_text()}\n",
            encoding="utf-8",
        )
        self.screenshot("page")
        return text_path

    def _create_task_row(self, entry_time: str, exit_time: str) -> None:
        page = self._page()
        rows = page.locator("#rows > .row:visible")
        previous = rows.count()
        self._action_locator("add_row").click()
        if page.locator("#rows").count():
            rows.nth(previous).wait_for()
            if rows.count() != previous + 1:
                raise SiteError("Could not identify the new task row.")
        else:
            page.wait_for_timeout(500)
        self._fill_optional("client_field", self.config.client)
        self._fill_required("project_field", self.config.project, fallback_label="project")
        self._fill_required("task_field", self.config.task, fallback_label="task")
        self._fill_required("task_start_field", entry_time, fallback_label="start")
        self._fill_required("task_end_field", exit_time, fallback_label="end")
        self._save_required()
        self._page().wait_for_timeout(1000)

    def _interval_row(self, start: str, end: str) -> Optional[Locator]:
        def times(row: Locator) -> Tuple[str, str]:
            return row.locator("input.start").input_value(), row.locator("input.end").input_value()

        overlapping = []
        for row in self._page().locator("#rows > .row:visible").all():
            begin, finish = times(row)
            if not begin or not finish:
                raise SiteError("ProperTime contains an incomplete task row. Review it before reporting.")
            if begin < end and start < finish:
                overlapping.append((begin, finish))
        if not overlapping:
            return None
        if overlapping == [(start, end)]:
            for row in self._task_rows().all():
                if times(row) == (start, end):
                    return row
        raise SiteError(f"Another task row overlaps {start}–{end}. Review the rows in ProperTime.")

    def reconcile_task_intervals(self, intervals: List[Tuple[str, Optional[str]]]) -> bool:
        latest_repaired = False
        for index, (start, end) in enumerate(intervals):
            if end is None or self._interval_row(start, end) is not None:
                continue
            self._create_task_row(start, end)
            if self._interval_row(start, end) is None:
                raise SiteError(f"Could not verify the saved task row for {start}–{end}.")
            latest_repaired = index == len(intervals) - 1
        return latest_repaired

    def _delete_task_row_if_present(self, rows: Optional[Locator] = None) -> None:
        page = self._page()
        if rows is None:
            rows = self._task_rows()
        count = rows.count()
        for index in range(count - 1, -1, -1):
            row = rows.nth(index)
            delete_override = self.config.selector("delete_task_row")
            target = row.locator(delete_override).first if delete_override else self._delete_control(row)
            if target is None:
                raise SiteError("Found today's task row but could not find its delete control")
            target.click()
            page.wait_for_timeout(300)
        if count:
            self._save_required()
            page.wait_for_timeout(700)

    def _exit_delete_control(self, time: str, punches: Optional[DailyPunches]) -> Locator:
        page = self._page()
        override = self.config.selector("delete_exit")
        if override:
            control = page.locator(override)
        elif punches is not None and time in punches.exits:
            row = page.locator("#punchesSection .punch-out.editable").filter(
                has=page.locator(f'.initialPunchTime[value="{time}"]'))
            control = row.locator(".punch-delete-button")
        else:
            raise SiteError("Could not identify the exit delete control. Set ui.delete_exit.")
        if control.count() != 1 or (punches is not None and control.evaluate(
                "el => el.closest('.punch-out')?.querySelector('.punch-input')?.value") != time):
            raise SiteError("Could not uniquely identify the delete control for today's latest exit.")
        return control

    def _delete_exit(self, control: Locator, time: str, punches: Optional[DailyPunches]) -> None:
        page = self._page()
        if punches is None:
            control.click()
            page.wait_for_timeout(400)
            self._save_required()
            page.wait_for_timeout(700)
            return
        prompt = page.evaluate("() => window.shouldDeletePunchMessage")
        def confirm(dialog):
            if prompt and dialog.type == "confirm" and dialog.message == prompt:
                dialog.accept()
            else:
                dialog.dismiss()
        control.locator("xpath=ancestor::*[contains(@class, 'punch-wrapper')][1]").hover()
        # The hover container itself has no area. Its absolutely positioned
        # trash icon is the hit target and bubbles the click to the container.
        icon = control.locator("img.delete-icon")
        target = icon if icon.count() == 1 else control
        page.on("dialog", confirm)
        try:
            target.click()
        finally:
            page.remove_listener("dialog", confirm)
        control.wait_for(state="detached")
        remaining = self.daily_punches()
        expected = sorted(punches.exits)
        expected.remove(time)
        if remaining is None or sorted(remaining.exits) != expected or remaining.entries != punches.entries:
            raise SiteError("Could not confirm removal of the selected exit.")

    def _option_name(self, field: str, name: str) -> re.Pattern:
        prefix = ""
        if field == "task":
            prefix = rf"(?:{re.escape(self.config.project)}\s*[-–—]\s*)?"
        return re.compile(rf"^\s*{prefix}{re.escape(name)}\s*$", re.I)

    def _task_rows(self) -> Locator:
        page = self._page()
        override = self.config.selector("task_row")
        if override:
            return page.locator(override)
        if page.locator("#rows").count():
            rows = page.locator("#rows > .row:visible")
            for field, value in (("project", self.config.project), ("task", self.config.task)):
                selected = page.locator(f"select.{field}s option:checked").filter(
                    has_text=self._option_name(field, value))
                rows = rows.filter(has=selected)
            return rows
        return page.locator("tr").filter(has_text=self.config.project).filter(has_text=self.config.task)

    def _verify_single_task_row(self) -> None:
        count = self._task_rows().count()
        if count != 1:
            raise SiteError(f"Expected exactly one {self.config.project}/{self.config.task} row; found {count}")

    def _fill_optional(self, selector_name: str, value: str) -> None:
        if value:
            self._fill_required(selector_name, value, fallback_label="client")

    def _fill_required(self, selector_name: str, value: str, fallback_label: str) -> None:
        override = self.config.selector(selector_name)
        locator: Optional[Locator]
        if override:
            locator = self._page().locator(override).last
        elif self._page().locator("#rows").count():
            row = self._page().locator("#rows > .row:visible").last
            if fallback_label in ("client", "project", "task"):
                field = row.locator(f"select.{fallback_label}s")
                options = field.locator("option").filter(has_text=self._option_name(fallback_label, value))
                options.first.wait_for(state="attached")
                if options.count() != 1:
                    raise SiteError(f"Multiple {fallback_label} options match {value!r}.")
                choice = options.evaluate("o => o.value")
                widget = row.locator(f"select.{fallback_label}s + .chosen-container")
                if widget.is_visible():
                    label = options.inner_text().strip()
                    if field.input_value() != choice or widget.locator(".chosen-single span").inner_text().strip() != label:
                        widget.locator(".chosen-single").click()
                        result = widget.locator("li.active-result").filter(has_text=re.compile(rf"^\s*{re.escape(label)}\s*$"))
                        if result.count() != 1:
                            raise SiteError(f"Could not identify {label!r} in the {fallback_label} menu.")
                        result.click()
                else:
                    field.select_option(value=choice, force=True)
                if field.input_value() != choice:
                    raise SiteError(f"ProperTime did not select {value!r} for {fallback_label}.")
                return
            locator = row.locator(f"input.{fallback_label}.timeField")
        else:
            label_patterns = {
                "client": re.compile(r"client|customer|לקוח", re.I),
                "project": re.compile(r"project|פרויקט", re.I),
                "task": re.compile(r"task|משימה", re.I),
                "start": re.compile(r"start|from|התחלה|משעה", re.I),
                "end": re.compile(r"end|to|סיום|עד שעה", re.I),
            }
            locator = self._page().get_by_label(label_patterns[fallback_label]).last
        if locator.count() == 0:
            raise SiteError(f"Could not locate {selector_name}; set ui.{selector_name} in config.json")
        tag = locator.evaluate("el => el.tagName.toLowerCase()")
        if tag == "select":
            try:
                locator.select_option(label=value)
            except Exception:
                locator.select_option(value=value)
        else:
            locator.fill(value)
            if fallback_label in ("client", "project", "task"):
                locator.press("ArrowDown")
                locator.press("Enter")

    def _action_locator(self, name: str, required: bool = True) -> Optional[Locator]:
        override = self.config.selector(name)
        if override:
            locator = self._page().locator(override).first
            if locator.count():
                return locator
        if name in ("add_row", "save") and self._page().locator("#rows").count():
            handler = "AddNewRow(" if name == "add_row" else "SaveChanges("
            control = self._page().locator(f'input[type=button][onclick^="{handler}"]:visible')
            if control.count() == 1:
                return control
        if name in ("enter", "exit") and self._page().locator("#punchToolbar").count():
            # The header's logout link also reads יציאה. Only the toolbar reports attendance.
            control = self._page().locator("#punchToolbar " + ("#punchInNow" if name == "enter" else "#punchOutNow"))
            if control.count() == 1 and control.is_visible():
                return control
            if required:
                raise SiteError(f"The reporting toolbar's {name} control is unavailable.")
            return None
        for pattern in TEXT[name]:
            regex = re.compile(pattern, re.I)
            for role in ("button", "link"):
                locator = self._page().get_by_role(role, name=regex).first
                if locator.count() and locator.is_visible():
                    return locator
        if required:
            raise SiteError(f"Could not locate {name}; set ui.{name} in config.json")
        return None

    def _save_if_present(self) -> None:
        if self._page().locator("#punchesSection").count() and not self.config.selector("save"):
            return  # Standard punch buttons save immediately. Save Changes belongs to task rows.
        save = self._action_locator("save", required=False)
        if save is not None:
            save.click()
            self._page().wait_for_timeout(600)

    def _save_required(self) -> None:
        page = self._page()
        save = self._action_locator("save")
        if page.locator("#rows").count() and (save.get_attribute("onclick") or "").startswith("SaveChanges("):
            # Wait for the site's own save request, including server-side validation.
            with page.expect_response(lambda r: r.request.method == "POST" and
                                      urlsplit(r.url).path.lower().endswith("/api/daily/save-changes")) as saved:
                save.click()
            response = saved.value
            if not response.ok:
                raise SiteError(f"ProperTime rejected the task row save (HTTP {response.status}).")
            result = response.json()
            if result.get("has_error"):
                error = result.get("error")
                reason = error.get("message") if isinstance(error, dict) else error
                raise SiteError(f"ProperTime could not save the task rows: {reason or 'no reason returned'}.")
        else:
            save.click()

    def _delete_control(self, root: Locator) -> Optional[Locator]:
        control = root.locator('input[type=image][onclick^="deleteRow("]')
        if control.count() == 1:
            return control
        regex = re.compile(r"delete|remove|מחק|הסר|×|x", re.I)
        for role in ("button", "link"):
            locator = root.get_by_role(role, name=regex).first
            if locator.count() and locator.is_visible():
                return locator
        titled = root.locator("[title*='delete' i], [title*='remove' i], [aria-label*='delete' i]").first
        return titled if titled.count() else None

    def _page(self) -> Page:
        if self.page is None:
            raise RuntimeError("Browser is not open")
        return self.page

