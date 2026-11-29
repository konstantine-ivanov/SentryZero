"""Battery level and external power: read from Linux, and turned into Telegram warnings.

On the CardputerZero the battery chip (bq27220) shows up as /sys/class/power_supply/bq27220-0.
There is no separate "USB plugged in" entry, so external power is read from the battery's
status: Charging, Full or Not charging mean the cable is in; Discharging means it isn't.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

EXTERNAL_STATUSES = ("Charging", "Full", "Not charging")
LOW_REARM_PCT = 5  # after a low-battery warning, warn again only once it has risen this much


@dataclass(frozen=True)
class PowerReading:
    capacity: int  # percent
    status: str  # the battery's status text from Linux

    @property
    def external_power(self) -> bool:
        return self.status in EXTERNAL_STATUSES

    @property
    def label(self) -> str:
        if self.status == "Charging":
            return "charging"
        return "on external power" if self.external_power else "on battery"


def read_power(root: Path = Path("/sys/class/power_supply")) -> PowerReading | None:
    """The first battery Linux knows about, or None (no battery, e.g. on a PC, or unreadable)."""
    try:
        for entry in sorted(Path(root).iterdir()):
            if (entry / "type").read_text().strip() != "Battery":
                continue
            capacity = int((entry / "capacity").read_text().strip())
            status_file = entry / "status"
            status = status_file.read_text().strip() if status_file.exists() else "Unknown"
            return PowerReading(capacity, status)
    except (OSError, ValueError):
        return None
    return None


class PowerMonitor:
    """Turns successive readings into warnings, each said once (no repeats every check)."""

    def __init__(self, low_pct: int):
        self.low_pct = low_pct
        self._external: bool | None = None  # None until the first reading
        self._low_warned = False

    def update(self, reading: PowerReading | None) -> list[str]:
        if reading is None:
            return []
        messages = []
        external, pct = reading.external_power, reading.capacity
        if self._external is not None and external != self._external:
            if external:
                messages.append(f"🔌 External power back · battery {pct}%")
            else:
                messages.append(f"🔌 External power lost · battery {pct}%")
        self._external = external

        if external or pct >= self.low_pct + LOW_REARM_PCT:
            self._low_warned = False
        elif pct <= self.low_pct and not self._low_warned:
            self._low_warned = True
            messages.append(f"🪫 Battery low · {pct}%. Plug in USB power.")
        return messages
