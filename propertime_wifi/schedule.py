from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Optional


@dataclass(frozen=True)
class ScheduleDecision:
    action: str
    reason: str


def decide(
    now: datetime,
    entry_at: Optional[datetime],
    latest_exit_at: Optional[datetime],
    first_exit_after_hours: int,
    exit_refresh_minutes: int,
) -> ScheduleDecision:
    if entry_at is None:
        return ScheduleDecision("enter", "No confirmed entry exists for today")

    first_exit_at = entry_at + timedelta(hours=first_exit_after_hours)
    if now < first_exit_at:
        return ScheduleDecision("wait", f"First exit is due at {first_exit_at.isoformat()}")

    if latest_exit_at is None:
        return ScheduleDecision("exit", "The first exit is due")

    refresh_at = latest_exit_at + timedelta(minutes=exit_refresh_minutes)
    if now >= refresh_at:
        return ScheduleDecision("exit", "The 15-minute exit refresh is due")
    return ScheduleDecision("wait", f"Next exit refresh is due at {refresh_at.isoformat()}")

