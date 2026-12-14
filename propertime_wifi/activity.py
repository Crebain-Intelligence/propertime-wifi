"""Sample elapsed idle time only. No keypresses or application details are read."""
from __future__ import annotations

import logging
import re
import subprocess
from dataclasses import dataclass
from typing import Optional


def idle_seconds() -> Optional[float]:
    try:
        output = subprocess.check_output(
            ["/usr/sbin/ioreg", "-c", "IOHIDSystem", "-r", "-d", "1"],
            timeout=5, text=True,
        )
        match = re.search(r'"HIDIdleTime"\s*=\s*(\d+)', output)
        if match:
            return int(match.group(1)) / 1_000_000_000
    except (OSError, subprocess.SubprocessError, UnicodeError):
        pass
    logging.warning("Could not read Mac idle time. Skipping activity detection.")
    return None


@dataclass
class Activity:
    first: Optional[float] = None
    last: Optional[float] = None

    def reset(self) -> None:
        self.first = self.last = None

    def sustained(self, now: float, idle: Optional[float], minutes: int, poll: int) -> bool:
        # Allow short reading pauses. Never count a long gap or a single wake
        # event as a sustained session, even if the Mac slept between polls.
        gap = max(120, 2 * poll)
        if idle is None or idle > gap:
            self.reset()
            return False
        event = now - idle
        if self.last is None or event - self.last > gap or event < self.last - 1:
            self.first = event
        self.last = event
        return idle <= poll and self.first is not None and event - self.first >= minutes * 60
