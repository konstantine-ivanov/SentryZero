"""Device values read from /proc, /sys and short subprocess calls: CPU load, temperature, Wi-Fi.

No camera or UI imports: the screen app and the Telegram status text both use this.
"""

from __future__ import annotations

import logging
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

log = logging.getLogger(__name__)


class CpuMeter:
    """The device's processor load, from /proc/stat, worked out at most once a second.

    Reading that small file takes microseconds, so showing the load costs next to nothing.
    """

    def __init__(self, stat_path: Path = Path("/proc/stat"), clock: Callable[[], float] = time.monotonic,
                 every_s: float = 1.0):
        self._path = Path(stat_path)
        self._clock = clock
        self._every_s = every_s
        self._lock = threading.Lock()
        self._last: tuple[int, int] | None = None   # (busy, total) at the last reading
        self._read_at: float | None = None
        self._pct: int | None = None

    def percent(self) -> int | None:
        with self._lock:
            now = self._clock()
            if self._read_at is not None and now - self._read_at < self._every_s:
                return self._pct
            self._read_at = now
            try:
                # "cpu  user nice system idle iowait irq softirq steal ..." (clock ticks since boot)
                values = [int(v) for v in self._path.read_text().splitlines()[0].split()[1:9]]
            except (OSError, ValueError, IndexError):
                return None
            total, idle = sum(values), values[3] + values[4]
            if self._last is not None and total > self._last[1]:
                busy = (total - idle) - self._last[0]
                self._pct = round(100 * busy / (total - self._last[1]))
            self._last = (total - idle, total)
            return self._pct


SYSTEM_CPU = CpuMeter()


def read_temperature_c(path: Path = Path("/sys/class/thermal/thermal_zone0/temp")) -> float | None:
    """The SoC temperature in degrees C (the file holds millidegrees), or None."""
    try:
        return int(Path(path).read_text().strip()) / 1000
    except (OSError, ValueError):
        return None


@dataclass(frozen=True)
class WifiInfo:
    connected: bool | None          # None: no Wi-Fi interface here
    ssid: str | None = None
    signal_dbm: int | None = None


def _tool_output(run, cmd: list[str]) -> str | None:
    try:
        done = run(cmd, capture_output=True, text=True, errors="replace", timeout=1)
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    if done.returncode != 0 or not (done.stdout or "").strip():
        return None
    return done.stdout


def read_ssid(run=subprocess.run, iface: str = "wlan0") -> str | None:
    """The network name, from the first of iwgetid, iw, nmcli that answers; None if none does."""
    out = _tool_output(run, ["iwgetid", "-r"])
    if out and out.strip():
        return out.strip()
    out = _tool_output(run, ["iw", "dev", iface, "link"])
    for line in (out or "").splitlines():
        line = line.strip()
        if line.startswith("SSID:") and line[5:].strip():
            return line[5:].strip()
    # "--rescan no": the saved list only; nmcli would otherwise scan when it is older than 30 s
    out = _tool_output(run, ["nmcli", "-t", "-f", "active,ssid", "dev", "wifi", "list", "--rescan", "no"])
    for line in (out or "").splitlines():
        if line.startswith("yes:") and line[4:].strip():
            return line[4:].strip()
    return None


def _signal_dbm(wireless: Path, iface: str) -> int | None:
    try:
        for line in Path(wireless).read_text().splitlines():
            name, sep, rest = line.partition(":")
            if sep and name.strip() == iface:
                return int(float(rest.split()[2].rstrip(".")))
    except (OSError, ValueError, IndexError):
        pass
    return None


def read_wifi(net_root: Path = Path("/sys/class/net"), wireless: Path = Path("/proc/net/wireless"),
              ssid: Callable[[], str | None] = read_ssid, iface: str = "wlan0") -> WifiInfo:
    try:
        up = (Path(net_root) / iface / "operstate").read_text().strip() == "up"
    except OSError:
        return WifiInfo(None)
    if not up:
        return WifiInfo(False)
    try:
        name = ssid()
    except Exception:
        log.exception("reading the Wi-Fi name failed")
        name = None
    return WifiInfo(True, name, _signal_dbm(wireless, iface))
