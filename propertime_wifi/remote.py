"""Decide which interval owns the next real-time punch."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional

from .activity import Activity, idle_seconds
from .config import Config
from .state import DayState, Session


@dataclass(frozen=True)
class Step:
    action: str
    target: str = ""
    update: Optional[Session] = None


WAIT = Step("wait")
OFFICE = Step("office")


@dataclass
class Planner:
    activity: Activity = field(default_factory=Activity)
    work_date: str = ""
    disconnected: Optional[float] = None

    def reset(self) -> None:
        self.activity.reset()
        self.disconnected = None

    def poll(self, config: Config, day: DayState, now: datetime, office: bool) -> Step:
        if self.work_date != day.work_date or office or not config.remote_enabled:
            self.reset()
            self.work_date = day.work_date

        stamp = now.timestamp()
        mode = day.session.mode
        elapsed = stamp - day.session.since
        if mode.startswith("opening_"):
            return Step("recover", mode.removeprefix("opening_"))
        if mode == "done":
            return WAIT
        if mode in ("remote", "return"):
            if office:
                # ProperTime pairs punches to the minute and rejects zero length.
                if day.active_entry_time == now.strftime("%H:%M"):
                    return WAIT
                return Step("close", "waiting")
            if mode == "remote":
                return Step("close", "done") if elapsed >= config.remote_hours * 3600 else WAIT

            # Check the persisted timestamp before accepting fresh wake input.
            timeout = config.return_idle_minutes * 60
            idle = idle_seconds()
            if elapsed >= timeout or (idle is not None and idle >= timeout):
                return Step("close", "done")
            if idle is not None and stamp - idle > day.session.since + 1:
                return Step("update", update=Session("return", stamp - idle))
            return WAIT

        if mode == "waiting":
            if not office:
                return Step("update", update=Session("cancelled", day.session.since))
            if elapsed >= config.office_delay_minutes * 60:
                return Step("begin", "office")
            return WAIT
        if mode == "cancelled":
            # A later arrival is a new connection. Never shorten the original gap.
            if office and elapsed >= config.office_delay_minutes * 60:
                return Step("begin", "office")
            return WAIT
        if office:
            return Step("begin", "office") if mode == "away" else OFFICE
        if not config.remote_enabled or mode == "manual":
            return WAIT

        if mode == "office":
            if self.disconnected is None:
                self.disconnected = stamp
            # A brief Wi-Fi dropout should not split the office interval.
            if stamp - self.disconnected < 120:
                return WAIT
            if day.latest_exit_at:
                return Step("update", update=Session("away", stamp))
            return Step("close", "away")

        # Limit new remote entries only. An overdue exit can run all day.
        if now.weekday() in (4, 5) or not 6 <= now.hour < 22:
            self.activity.reset()
            return WAIT
        if mode == "idle" and datetime.fromtimestamp(
            stamp + config.remote_hours * 3600, now.tzinfo
        ).date() != now.date():
            return WAIT
        if self.activity.sustained(stamp, idle_seconds(), config.remote_activity_minutes,
                                   config.wifi_poll_seconds):
            return Step("begin", "return" if mode == "away" else "remote")
        return WAIT
