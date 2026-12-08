from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass
from functools import lru_cache
from typing import Optional


def _run(*args: str) -> str:
    completed = subprocess.run(
        args,
        check=False,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        timeout=10,
    )
    return completed.stdout.strip()


def _run_with_input(args, value: str) -> str:
    completed = subprocess.run(
        args,
        input=value,
        check=False,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        timeout=10,
    )
    return completed.stdout.strip()


@dataclass(frozen=True)
class NetworkIdentity:
    ssid: Optional[str]
    profile_id: Optional[str]

    @property
    def connected(self) -> bool:
        return bool(self.ssid or self.profile_id)


@lru_cache(maxsize=1)
def wifi_device() -> str:
    output = _run("/usr/sbin/networksetup", "-listallhardwareports")
    blocks = output.split("\n\n")
    for block in blocks:
        if re.search(r"Hardware Port:\s*(Wi-Fi|AirPort)", block, re.I):
            match = re.search(r"Device:\s*(\S+)", block)
            if match:
                return match.group(1)
    return "en0"


def current_network() -> NetworkIdentity:
    device = wifi_device()
    ssid: Optional[str] = None
    summary = _run("/usr/sbin/ipconfig", "getsummary", device)
    match = re.search(r"^\s*SSID\s*:\s*(.+?)\s*$", summary, re.M)
    if match:
        value = match.group(1).strip()
        if value and value != "<redacted>":
            ssid = value

    if not ssid:
        output = _run("/usr/sbin/networksetup", "-getairportnetwork", device)
        match = re.search(r"(?:Current Wi-Fi Network|Current AirPort Network):\s*(.+)$", output)
        if match:
            ssid = match.group(1).strip()

    # Modern macOS hides SSIDs from command-line programs without Location
    # permission. The SystemConfiguration profile ID is still available and is
    # a stable, non-secret identifier for a saved Wi-Fi network.
    scutil = _run_with_input(
        ["/usr/sbin/scutil"],
        f"show State:/Network/Interface/{device}/AirPort\n",
    )
    match = re.search(r"^\s*ProfileID\s*:\s*(\S+)\s*$", scutil, re.M)
    profile_id = match.group(1) if match else None
    return NetworkIdentity(ssid=ssid, profile_id=profile_id)


def current_ssid() -> Optional[str]:
    return current_network().ssid


def matches_target(network: NetworkIdentity, target_ssid: str, target_network_id: str) -> bool:
    if target_network_id and network.profile_id == target_network_id:
        return True
    return bool(target_ssid and network.ssid == target_ssid)

