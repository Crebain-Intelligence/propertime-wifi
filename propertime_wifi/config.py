from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timezone, tzinfo
from pathlib import Path
from typing import Dict
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

LOCALTIME = Path("/etc/localtime")
ZONEINFO_DIRECTORY = Path("/usr/share/zoneinfo")


class ConfigError(ValueError):
    pass


@dataclass(frozen=True)
class Config:
    enabled: bool
    target_ssid: str = ""
    target_network_id: str = ""
    timezone: str = ""
    propertime_url: str = "https://app.propertime.co.il/"
    project: str = ""
    task: str = ""
    client: str = ""
    first_exit_after_hours: int = 6
    exit_refresh_minutes: int = 15
    wifi_poll_seconds: int = 20
    headless: bool = True
    notify_on_success: bool = True
    ui: Dict[str, str] = field(default_factory=dict)

    # Set by the explicit Start Automation action; preserved across service restarts.
    start_request: str = ""

    remote_enabled: bool = True
    remote_hours: int = 9
    remote_activity_minutes: int = 10
    office_delay_minutes: int = 10
    return_idle_minutes: int = 15

    @property
    def reporting_timezone(self) -> tzinfo:
        try:
            name = self.timezone
            if not name:
                # macOS points /etc/localtime at the selected IANA zone file.
                local = LOCALTIME.resolve(strict=True)
                name = local.relative_to(ZONEINFO_DIRECTORY.resolve(strict=True)).as_posix()
            return ZoneInfo(name)
        except (OSError, RuntimeError, ValueError, ZoneInfoNotFoundError):
            return timezone.utc

    def reporting_now(self) -> datetime:
        return datetime.now(self.reporting_timezone)

    @classmethod
    def load(cls, path: Path, *, require_assignment: bool = True) -> "Config":
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError as exc:
            raise ConfigError(f"Configuration file not found: {path}") from exc
        except json.JSONDecodeError as exc:
            raise ConfigError(f"Invalid JSON in {path}: {exc}") from exc

        config = cls(**raw)
        if not config.target_ssid and not config.target_network_id:
            raise ConfigError(
                "No target network is configured. Connect to it and run ./manage capture-network"
            )
        if config.first_exit_after_hours <= 0:
            raise ConfigError("first_exit_after_hours must be positive")
        if config.exit_refresh_minutes <= 0:
            raise ConfigError("exit_refresh_minutes must be positive")
        if config.wifi_poll_seconds < 5:
            raise ConfigError("wifi_poll_seconds must be at least 5")
        if type(config.remote_enabled) is not bool:
            raise ConfigError("remote_enabled must be true or false")
        for name, maximum in (("remote_hours", 23), ("remote_activity_minutes", 60),
                              ("office_delay_minutes", 60), ("return_idle_minutes", 120)):
            value = getattr(config, name)
            if type(value) is not int or not 1 <= value <= maximum:
                raise ConfigError(f"{name} must be an integer from 1 to {maximum}")
        if require_assignment and (not config.project.strip() or not config.task.strip()):
            raise ConfigError("project and task are required")
        return config

    def selector(self, name: str) -> str:
        return self.ui.get(name, "").strip()

