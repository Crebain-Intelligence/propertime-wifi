from __future__ import annotations

import argparse
import fcntl
import json
import logging
import os
import signal
import sys
import time
from dataclasses import replace
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Callable, Iterator, Optional

from playwright.sync_api import TimeoutError as PlaywrightTimeout

from .config import Config, ConfigError
from .notify import notify
from .remote import OFFICE, WAIT, Planner, Step
from .schedule import decide
from .site import DailyPunches, ProperTimeSite, SignInRequired, SiteError
from .state import DayState, Session, StateStore
from .wifi import current_network, matches_target


APP_SUPPORT = Path.home() / "Library" / "Application Support" / "ProperTimeWiFi"
PROFILE_DIR = APP_SUPPORT / "browser-profile"
STATE_DB = APP_SUPPORT / "state.sqlite3"
ARTIFACTS_DIR = APP_SUPPORT / "artifacts"
LOCK_FILE = APP_SUPPORT / "service.lock"
PAUSE_FILE = APP_SUPPORT / "paused-date"
LOGIN_MARKER = APP_SUPPORT / "login.ok"
LOGIN_REQUIRED = APP_SUPPORT / "login.required"
LOG_DIR = Path.home() / "Library" / "Logs" / "ProperTimeWiFi"
STOP = False


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="ProperTime Wi-Fi automation")
    parser.add_argument(
        "command",
        choices=(
            "run",
            "once",
            "login",
            "login-auto",
            "diagnose",
            "check-page",
            "list-assignments",
            "network",
            "capture-network",
            "manual-entry",
            "manual-exit",
        ),
    )
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument(
        "--app-notifies", action="store_true",
        help="Let the app announce the result of a manual entry or exit.",
    )
    return parser.parse_args()


def configure_logging() -> None:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        handlers=[
            logging.FileHandler(LOG_DIR / "service.log", encoding="utf-8"),
            logging.StreamHandler(),
        ],
    )


@contextmanager
def process_lock() -> Iterator[None]:
    APP_SUPPORT.mkdir(parents=True, exist_ok=True)
    with LOCK_FILE.open("w") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise RuntimeError("Another ProperTime automation process is already running") from exc
        handle.write(str(os.getpid()))
        handle.flush()
        yield


@contextmanager
def browser_access(wait: bool = True) -> Iterator[bool]:
    lock = STATE_DB.with_name("browser.lock")
    lock.parent.mkdir(parents=True, exist_ok=True)
    with lock.open("a") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX if wait else fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
            return
        yield True


def now_in(config: Config) -> datetime:
    return config.reporting_now()


def parse_timestamp(value: Optional[str]) -> Optional[datetime]:
    return datetime.fromisoformat(value) if value else None


def time_today(value: str, now: datetime) -> datetime:
    parsed = datetime.strptime(value, "%H:%M").time()
    candidate = datetime.combine(now.date(), parsed, tzinfo=now.tzinfo)
    # ProperTime can display an exit beyond midnight as 24+ hours, but a normal
    # realtime entry for Today should never be in the future. Refuse ambiguity.
    if candidate > now:
        raise SiteError(f"Today's entry time {value} is in the future")
    return candidate


class PauseRequested(Exception):
    """A pause arrived after the reporting page opened but before punch-in."""


def paused_on(work_date: str) -> bool:
    try:
        return PAUSE_FILE.read_text(encoding="utf-8").strip() == work_date
    except FileNotFoundError:
        return False


def ensure_entry(
    config: Config, store: StateStore, site: ProperTimeSite, now: datetime,
    reserve: Optional[Callable[[], bool]] = None,
) -> tuple[str, bool]:
    work_date = now.date().isoformat()
    state = store.get_day(work_date)
    entry_time, created = site.ensure_entry(
        state.entry_time, reserve or (lambda: store.reserve_entry(work_date))
    )
    if created or not state.entry_at:
        mode = "office" if reserve else "manual"
        store.record_entry(work_date, entry_time, time_today(entry_time, now_in(config)),
                           Session(mode, now.timestamp()))
    if created:
        store.log("info", "entry_created", {"time": entry_time}, now)
        logging.info("Created today's entry at %s", entry_time)
        if config.notify_on_success:
            notify("ProperTime", f"Entry recorded at {entry_time}")
    return entry_time, created


def replace_exit(
    config: Config,
    store: StateStore,
    site: ProperTimeSite,
    now: datetime,
    entry_time: str,
    expect_existing_exit: bool,
    session: Optional[Session] = None,
) -> str:
    work_date = now.date().isoformat()
    exit_time = site.replace_exit_and_task(
        entry_time, now, expect_existing_exit=expect_existing_exit
    )
    store.record_exit(work_date, exit_time, now, session)
    store.log(
        "info",
        "exit_and_task_replaced",
        {"entry": entry_time, "exit": exit_time, "project": config.project, "task": config.task},
        now,
    )
    logging.info("Replaced exit and task row at %s", exit_time)
    if config.notify_on_success:
        notify("ProperTime", f"Exit and task row updated to {exit_time}")
    return exit_time


def reconcile_intervals(
    config: Config, store: StateStore, site: ProperTimeSite, now: datetime,
    punches: DailyPunches, reserve_additional: Optional[Callable[[str], bool]] = None,
    *, mode: str = "office",
) -> tuple[str, bool]:
    work_date = now.date().isoformat()
    intervals = punches.intervals()
    first_entry = intervals[0][0]
    state = store.get_day(work_date)
    if state.entry_time and first_entry != state.entry_time.zfill(5):
        raise SiteError("Today's entry differs from the saved time. Review the attendance record.")
    if not state.entry_time or not state.entry_at:
        store.record_entry(work_date, first_entry, time_today(first_entry, now), Session(mode, now.timestamp()))
        state = store.get_day(work_date)
    latest_entry, latest_exit = intervals[-1]
    if state.active_entry_time != latest_entry or (latest_exit is None and state.latest_exit_at is not None):
        store.record_active_entry(work_date, latest_entry, time_today(latest_entry, now), exit_time=latest_exit)
    elif state.latest_exit_time != latest_exit:
        store.observe_exit(work_date, latest_exit, now)
    if latest_exit is None or reserve_additional is None:
        return latest_entry, False

    entry = site.add_entry(punches, reserve_additional)
    store.record_active_entry(work_date, entry, time_today(entry, now_in(config)), Session(mode, now.timestamp()))
    store.log("info", "additional_entry_created", {"time": entry, "after_exit": latest_exit}, now)
    logging.info("Created an additional entry at %s", entry)
    if config.notify_on_success:
        notify("ProperTime", f"Additional entry recorded at {entry}")
    return entry, True


def log_manual_failure(store: StateStore, site: ProperTimeSite, action: str, exc: Exception, now: datetime) -> None:
    details = {"error": str(exc)}
    try:
        details["screenshot"] = str(site.screenshot(f"manual-{action}-error"))
    except Exception:
        logging.exception("Could not capture manual %s failure", action)
    store.log("error", f"manual_{action}_failed", details, now)


def manual_entry(config: Config, store: StateStore) -> None:
    now = now_in(config)
    work_date = now.date().isoformat()
    with ProperTimeSite(config, PROFILE_DIR, ARTIFACTS_DIR) as site:
        try:
            site.open_today()
            punches = site.daily_punches()
            if punches is not None and punches.entries:
                entry_time, created = reconcile_intervals(
                    config, store, site, now, punches,
                    lambda after_exit: store.reserve_additional_entry(work_date, after_exit), mode="manual",
                )
                print(f"Additional entry recorded at {entry_time}." if created
                      else f"Entry is already open at {entry_time}.")
                return

            entry_time, created = ensure_entry(config, store, site, now)
            if created:
                print(f"Entry recorded at {entry_time}.")
            else:
                print(f"Entry was already recorded at {entry_time}.")
        except SignInRequired:
            raise
        except Exception as exc:
            log_manual_failure(store, site, "entry", exc, now)
            raise


def manual_exit(config: Config, store: StateStore) -> None:
    now = now_in(config)
    work_date = now.date().isoformat()
    state = store.get_day(work_date)
    if not state.entry_time:
        raise SiteError("Record or confirm today's entry before manually updating the exit.")
    with ProperTimeSite(config, PROFILE_DIR, ARTIFACTS_DIR) as site:
        try:
            site.open_today()
            entry_time, _ = ensure_entry(config, store, site, now)
            punches = site.daily_punches()
            if punches is not None and punches.entries:
                entry_time, _ = reconcile_intervals(config, store, site, now, punches)
                state = store.get_day(work_date)
            exit_time = replace_exit(
                config,
                store,
                site,
                now,
                entry_time,
                expect_existing_exit=bool(state.latest_exit_at),
                session=Session("done", now.timestamp()),
            )
            print(f"Exit and task row updated to {exit_time}.")
        except SignInRequired:
            raise
        except Exception as exc:
            log_manual_failure(store, site, "exit", exc, now)
            raise


def run_transition(
    config: Config, store: StateStore, site: ProperTimeSite, now: datetime,
    day: DayState, step: Step,
) -> None:
    """Apply one planned transition under the reporting browser lock."""
    date = day.work_date

    def check_current() -> None:
        if STOP or paused_on(date) or now_in(config).date() != now.date():
            raise PauseRequested

    check_current()
    if step.action == "close":
        if not day.active_entry_time:
            raise SiteError("Cannot close an unconfirmed interval.")
        exit_time = site.replace_exit_and_task(
            day.active_entry_time, now, expect_existing_exit=False, finalize_only=True
        )
        confirmed = now_in(config)
        store.record_exit(date, exit_time, confirmed, Session(step.target, confirmed.timestamp()))
        store.log("info", "session_closed", {"mode": day.session.mode, "exit": exit_time}, confirmed)
        if config.notify_on_success:
            notify("ProperTime", f"Exit and task row recorded at {exit_time}")
        return

    punches = site.daily_punches()
    if punches is None:
        raise SiteError("Automatic split days require the standard ProperTime daily page.")
    intervals = punches.intervals() if punches.entries or punches.exits else []

    def reserve(after_exit: Optional[str] = None) -> bool:
        # Loading Today can take long enough to switch networks or pause.
        office = matches_target(current_network(), config.target_ssid, config.target_network_id)
        if office != (step.target == "office"):
            raise PauseRequested
        check_current()
        pending = Session("opening_" + step.target, now_in(config).timestamp())
        if after_exit is None:
            return store.reserve_entry(date, pending)
        return store.reserve_additional_entry(date, after_exit, pending)

    if day.entry_time:
        if not intervals or intervals[0][0] != day.entry_time:
            raise SiteError("Today's punch history changed before starting a new interval.")
        previous = (day.active_entry_time, day.latest_exit_time)
        if step.action == "recover":
            if len(intervals) < 2 or intervals[-2] != previous or intervals[-1][1] is not None:
                raise SiteError("An additional entry was attempted but is still unconfirmed.")
            entry = intervals[-1][0]
        else:
            if intervals[-1] != previous or not day.latest_exit_time:
                raise SiteError("The previous entry and exit no longer match ProperTime.")
            site.reconcile_task_intervals(intervals)
            entry = site.add_entry(punches, reserve)
    elif intervals:
        if len(intervals) != 1 or intervals[0][1] is not None:
            # Never extend or append to a day completed outside the service.
            store.change_session(day, Session("done", now.timestamp()))
            return
        entry = intervals[0][0]
    elif step.action == "recover":
        raise SiteError("A remote entry was attempted but is still unconfirmed.")
    else:
        entry, _ = site.ensure_entry(None, reserve)

    confirmed = now_in(config)
    entry_at = time_today(entry, confirmed)
    since = confirmed.timestamp()
    if step.action == "recover":
        since = max(day.session.since, entry_at.timestamp())
    elif intervals and not day.entry_time:
        since = entry_at.timestamp()
    session = Session(step.target, since)
    if day.entry_time:
        store.record_active_entry(date, entry, entry_at, session)
    else:
        store.record_entry(date, entry, entry_at, session)
    if store.start_pending(config.start_request, date):
        store.finish_start(config.start_request)
    store.log("info", "session_started", {"mode": step.target, "entry": entry}, confirmed)
    if config.notify_on_success:
        notify("ProperTime", f"Entry confirmed at {entry}")


def run_cycle(config: Config, store: StateStore, *, start_request: str = "",
              step: Step = OFFICE, expected: Optional[DayState] = None) -> None:
    now = now_in(config)
    work_date = now.date().isoformat()
    state = store.get_day(work_date)
    if STOP or paused_on(work_date) or (expected is not None and expected != state):
        return
    if step == OFFICE and state.session.mode not in ("office", "idle", "manual"):
        return

    if start_request and not store.start_pending(start_request, work_date):
        start_request = ""

    def reserve_entry(after_exit: Optional[str] = None) -> bool:
        if STOP or paused_on(work_date) or now_in(config).date() != now.date():
            raise PauseRequested
        if after_exit is not None:
            return store.reserve_additional_entry(work_date, after_exit, start_request=start_request)
        return store.reserve_entry(work_date, start_request=start_request)

    with ProperTimeSite(config, PROFILE_DIR, ARTIFACTS_DIR) as site:
        try:
            site.open_today()
            if step != OFFICE:
                run_transition(config, store, site, now, state, step)
                return
            entry_time, created = ensure_entry(config, store, site, now, reserve_entry)
            punches = site.daily_punches()
            if punches is not None and punches.entries:
                entry_time, added = reconcile_intervals(
                    config, store, site, now, punches,
                    reserve_entry if start_request and not created else None,
                )
                created = created or added
            if start_request:
                store.finish_start(start_request)
                logging.info("Start Automation: %s entry at %s",
                             "recorded" if created else "confirmed existing", entry_time)
            state = store.get_day(work_date)
            decision = decide(
                now, parse_timestamp(state.entry_at), parse_timestamp(state.latest_exit_at),
                config.first_exit_after_hours, config.exit_refresh_minutes,
            )
            logging.info("Decision: %s — %s", decision.action, decision.reason)
            if (decision.action == "exit" and not STOP and not paused_on(work_date)
                    and now_in(config).date() == now.date()):
                replace_exit(
                    config,
                    store,
                    site,
                    now,
                    entry_time,
                    expect_existing_exit=bool(state.latest_exit_at),
                )
        except SignInRequired:
            raise
        except PauseRequested:
            return
        except Exception as exc:
            path = site.screenshot("error")
            store.log("error", "cycle_failed", {"error": str(exc), "screenshot": str(path)}, now)
            notify("ProperTime automation needs attention", str(exc))
            raise


def service_loop(config: Config, config_path: Optional[Path] = None) -> None:
    if not config.enabled:
        raise ConfigError("config.json has enabled=false; finish setup, then enable it")
    store = StateStore(STATE_DB)
    planner = Planner()
    was_connected = False
    was_waiting_for_login = False
    last_attempt_at: Optional[float] = None
    last_seen_date: Optional[str] = None
    last_poll_at: Optional[datetime] = None
    active_session_date: Optional[str] = None
    retry_date: Optional[str] = None
    try:
        while not STOP:
            if config_path is not None:
                try:
                    updated = Config.load(config_path)
                except ConfigError as exc:
                    logging.warning("Waiting for valid settings: %s", exc)
                    time.sleep(config.wifi_poll_seconds)
                    continue
                if not updated.enabled:
                    return
                if (updated.target_ssid, updated.target_network_id) != (config.target_ssid, config.target_network_id):
                    was_connected = False
                    last_attempt_at = None
                config = updated
            now = now_in(config)
            work_date = now.date().isoformat()
            connected = matches_target(
                current_network(), config.target_ssid, config.target_network_id
            )
            now_mono = time.monotonic()
            retry_allowed = last_attempt_at is None or now_mono - last_attempt_at >= 60
            state = store.get_day(work_date)
            needs_login = LOGIN_REQUIRED.exists()
            login_restored = was_waiting_for_login and not needs_login
            new_connection = connected and (not was_connected or login_restored)
            long_gap = last_poll_at is not None and (now - last_poll_at).total_seconds() > 120
            resumed_on_new_day = (
                connected
                and long_gap
                and last_seen_date is not None
                and work_date != last_seen_date
            )
            start_pending = store.start_pending(config.start_request, work_date)
            if new_connection or resumed_on_new_day:
                active_session_date = work_date
                retry_date = work_date
            if paused_on(work_date):
                planner.reset()
                step = WAIT
            else:
                step = planner.poll(config, state, now, connected)
            if step.update is not None:
                store.change_session(state, step.update)
                step = WAIT
            if step == OFFICE:
                decision = decide(
                    now, parse_timestamp(state.entry_at), parse_timestamp(state.latest_exit_at),
                    config.first_exit_after_hours, config.exit_refresh_minutes,
                )
                should_run = (start_pending or retry_date == work_date or decision.action == "exit"
                              or (active_session_date == work_date and decision.action == "enter"))
            else:
                should_run = step != WAIT
            if should_run and not needs_login and (retry_allowed or login_restored):
                try:
                    if not paused_on(work_date):
                        with browser_access(wait=False) as available:
                            if not available:
                                time.sleep(config.wifi_poll_seconds)
                                continue
                            last_attempt_at = now_mono
                            if step != OFFICE:
                                run_cycle(config, store, step=step, expected=state)
                            elif start_pending:
                                run_cycle(config, store, start_request=config.start_request)
                            else:
                                run_cycle(config, store)
                            retry_date = None
                            last_attempt_at = None
                except SignInRequired as exc:
                    LOGIN_REQUIRED.touch()
                    LOGIN_MARKER.unlink(missing_ok=True)
                    needs_login = True
                    logging.warning("%s", exc)
                    notify("ProperTime sign-in required", str(exc))
                except Exception:
                    retry_date = work_date
                    logging.exception("Automation cycle failed")
            if was_connected and not connected:
                logging.info("Left office Wi-Fi")
                active_session_date = None
                retry_date = None
            was_waiting_for_login = needs_login
            was_connected = connected
            last_seen_date = work_date
            last_poll_at = now
            time.sleep(config.wifi_poll_seconds)
    finally:
        store.close()


def login(config: Config, automatic: bool = False) -> None:
    LOGIN_MARKER.unlink(missing_ok=True)
    visible_config = Config(**{**config.__dict__, "headless": False})
    with ProperTimeSite(visible_config, PROFILE_DIR, ARTIFACTS_DIR) as site:
        page = site._page()
        page.goto(config.propertime_url, wait_until="domcontentloaded")
        if automatic:
            print("Log in to ProperTime in the opened browser. This window will close automatically.")
            deadline = time.monotonic() + 600
            while time.monotonic() < deadline:
                if site.reporting_screen_visible():
                    break
                page.wait_for_timeout(1000)
            else:
                raise SiteError("Timed out waiting for the signed-in reporting page. Open Today after signing in.")
        else:
            print(
                "Log in to ProperTime in the opened browser. "
                "Return here and press Enter when Today is visible."
            )
            input()
        if not site.reporting_screen_visible():
            raise SiteError("Could not verify the signed-in reporting page. Open Today after signing in.")
        site.remember_session()
    with ProperTimeSite(replace(config, headless=True), PROFILE_DIR, ARTIFACTS_DIR) as reopened:
        reopened.check_reporting_page()
        reopened.remember_session()
    LOGIN_MARKER.write_text(datetime.now().isoformat() + "\n", encoding="utf-8")
    LOGIN_REQUIRED.unlink(missing_ok=True)
    print("Sign-in verified in a new browser session.")


def diagnose(config: Config) -> None:
    network = current_network()
    report = {
        "configured_ssid": config.target_ssid,
        "configured_network_id": config.target_network_id,
        "current_ssid": network.ssid,
        "current_network_id": network.profile_id,
        "connected_to_target": matches_target(
            network, config.target_ssid, config.target_network_id
        ),
        "enabled": config.enabled,
        "exit_refresh_minutes": config.exit_refresh_minutes,
        "profile_exists": PROFILE_DIR.exists(),
    }
    print(json.dumps(report, indent=2, ensure_ascii=False))
    with ProperTimeSite(config, PROFILE_DIR, ARTIFACTS_DIR) as site:
        site.open_today()
        path = site.dump_diagnostics()
        print(f"Captured diagnostics: {path}")


def print_network() -> None:
    network = current_network()
    print(
        json.dumps(
            {"ssid": network.ssid, "network_id": network.profile_id, "connected": network.connected},
            indent=2,
            ensure_ascii=False,
        )
    )


def capture_network(config_path: Path) -> None:
    network = current_network()
    if not network.connected or not network.profile_id:
        raise ConfigError("No connected Wi-Fi network could be identified")
    try:
        raw = json.loads(config_path.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError) as exc:
        raise ConfigError(f"Could not read {config_path}: {exc}") from exc
    previous_id = raw.get("target_network_id")
    raw["target_network_id"] = network.profile_id
    if network.ssid and network.ssid != "<redacted>":
        raw["target_ssid"] = network.ssid
    elif network.profile_id != previous_id or raw.get("target_ssid") == "<redacted>":
        raw["target_ssid"] = ""
    config_path.write_text(json.dumps(raw, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print("Captured the currently connected Wi-Fi as the target network.")


def handle_signal(signum, frame) -> None:
    global STOP
    STOP = True


def main() -> int:
    args = parse_args()
    configure_logging()
    try:
        if args.command == "network":
            print_network()
            return 0
        if args.command == "capture-network":
            capture_network(args.config)
            return 0
        config = Config.load(args.config, require_assignment=args.command not in (
            "login", "login-auto", "check-page", "list-assignments", "diagnose",
        ))
        if args.command in ("login", "login-auto"):
            with browser_access():
                login(config, automatic=args.command == "login-auto")
            return 0
        if args.command == "diagnose":
            with browser_access():
                diagnose(config)
            return 0
        if args.command in ("check-page", "list-assignments"):
            # Only visit Today; the user's interactive sign-in stays in the visible browser.
            try:
                with browser_access(), ProperTimeSite(replace(config, headless=True), PROFILE_DIR, ARTIFACTS_DIR) as site:
                    site.check_reporting_page()
                    if args.command == "list-assignments":
                        print(json.dumps(site.assignment_options()))
            except SiteError as exc:
                print(str(exc), flush=True)
                return 2
            except Exception:
                logging.exception("Failed to check the ProperTime page")
                print("Could not open ProperTime. Check your connection and retry. Details are in Logs.", flush=True)
                return 2
            return 0
        if args.command in ("manual-entry", "manual-exit"):
            if args.app_notifies:
                config = replace(config, notify_on_success=False)
            store = StateStore(STATE_DB)
            try:
                with browser_access():
                    if args.command == "manual-entry":
                        manual_entry(config, store)
                    else:
                        manual_exit(config, store)
            except SignInRequired as exc:
                LOGIN_REQUIRED.touch()
                LOGIN_MARKER.unlink(missing_ok=True)
                logging.error("%s", exc)
                print(str(exc), flush=True)
                return 2
            except (SiteError, RuntimeError) as exc:
                logging.error("%s", exc)
                print(str(exc), flush=True)
                return 2
            except Exception as exc:
                logging.exception("Failed to complete %s", args.command)
                reason = "ProperTime timed out" if isinstance(exc, PlaywrightTimeout) else "Unexpected reporting error"
                print(f"{reason}. Check Today in ProperTime before retrying. See Logs for details.", flush=True)
                return 2
            finally:
                store.close()
            return 0
        with process_lock():
            if args.command == "once":
                store = StateStore(STATE_DB)
                try:
                    with browser_access():
                        run_cycle(config, store)
                finally:
                    store.close()
            else:
                signal.signal(signal.SIGTERM, handle_signal)
                signal.signal(signal.SIGINT, handle_signal)
                service_loop(config, args.config)
        return 0
    except (ConfigError, SiteError, RuntimeError) as exc:
        logging.error("%s", exc)
        return 2


if __name__ == "__main__":
    sys.exit(main())

