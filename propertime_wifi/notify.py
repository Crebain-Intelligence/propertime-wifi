from __future__ import annotations

import os
import subprocess
from pathlib import Path


def notify(title: str, message: str) -> None:
    helper = os.environ.get("PROPERTIME_NOTIFICATION_COMMAND", "").strip()
    if helper and Path(helper).is_file():
        subprocess.run([helper, "--notify", title, message], check=False, timeout=15)
        return
    script = "display notification " + _quote(message) + " with title " + _quote(title)
    subprocess.run(["/usr/bin/osascript", "-e", script], check=False, timeout=10)


def _quote(value: str) -> str:
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'

