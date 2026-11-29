"""What the top bar shows on every screen: CPU load, Wi-Fi, battery and time."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable

from sentryzero.power import PowerReading, read_power
from sentryzero.sysinfo import SYSTEM_CPU, CpuMeter  # noqa: F401  (CpuMeter stays importable from here)


@dataclass(frozen=True)
class TopStatus:
    wifi: bool | None              # None: this device has no Wi-Fi interface (e.g. a PC in tests)
    battery: PowerReading | None
    time_text: str
    cpu_pct: int | None = None     # the whole device's processor load; None: not known yet


def read_top_status(net_root: Path = Path("/sys/class/net"), power: Callable = read_power,
                    now: Callable[[], datetime] = datetime.now,
                    cpu: Callable[[], int | None] = SYSTEM_CPU.percent) -> TopStatus:
    state_file = Path(net_root) / "wlan0" / "operstate"
    try:
        wifi: bool | None = state_file.read_text().strip() == "up"
    except OSError:
        wifi = None
    return TopStatus(wifi, power(), now().strftime("%H:%M"), cpu())
