"""Status text for Telegram (/status, the pinned message): pure formatting plus one device read."""

from __future__ import annotations

import logging
import shutil
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable

from sentryzero.power import PowerReading, read_power
from sentryzero.settings import RecordingSettings
from sentryzero.storage import existing_parent, free_bytes, measure, piece_bytes
from sentryzero.storage_notice import storage_level
from sentryzero.sysinfo import SYSTEM_CPU, WifiInfo, read_temperature_c, read_wifi

log = logging.getLogger(__name__)

GB = 10**9  # same unit as service.GB


def _safe(read: Callable, unknown, what: str):
    try:
        return read()
    except Exception:
        log.exception("reading %s failed", what)
        return unknown


def count(n: int, word: str) -> str:
    return f"{n} {word}" if n == 1 else f"{n} {word}s"


def hhmm(ts: float) -> str:
    return datetime.fromtimestamp(ts).strftime("%H:%M")


@dataclass(frozen=True)
class DeviceFacts:
    cpu_pct: int | None
    temp_c: float | None
    wifi: WifiInfo
    power: PowerReading | None
    free_gb: float | None
    used_gb: float | None = None
    limit_gb: float | None = None
    full: bool = False


def read_device_facts(clips_dir: Path,
                      power: Callable[[], PowerReading | None] = read_power,
                      disk_usage: Callable = shutil.disk_usage,
                      cpu: Callable[[], int | None] = SYSTEM_CPU.percent,
                      temp: Callable[[], float | None] = read_temperature_c,
                      wifi: Callable[[], WifiInfo] = read_wifi,
                      recording: RecordingSettings | None = None) -> DeviceFacts:
    free = used = limit = None
    full = False
    if recording is not None:
        try:
            use = measure(Path(clips_dir), int(recording.storage_limit_gb * GB), int(recording.min_free_gb * GB),
                          disk_usage)
            free, used, limit = use.free / GB, use.used / GB, recording.storage_limit_gb
            full = storage_level(use, piece_bytes(recording)) == 100
        except OSError:
            pass
    else:
        try:
            free = free_bytes(existing_parent(Path(clips_dir)), disk_usage) / GB
        except OSError:
            pass
    return DeviceFacts(_safe(cpu, None, "CPU load"), _safe(temp, None, "temperature"),
                       _safe(wifi, WifiInfo(None), "Wi-Fi"), _safe(power, None, "battery"), free,
                       used, limit, full)


def session_lines(armed: bool, uptime_s: int, clips: int, alerts: int,
                  last_event: tuple[str, str] | None) -> list[str]:
    minutes = int(uptime_s) // 60
    last = f"{last_event[0]} ({last_event[1]})" if last_event else "none"
    return [f"Armed: {'yes' if armed else 'no'}",
            f"Uptime: {minutes // 60}h {minutes % 60}m",
            f"Clips since start: {clips} · person alerts: {alerts}",
            f"Last event: {last}"]


def device_lines(d: DeviceFacts, muted_until: str | None) -> list[str]:
    cpu = f"{d.cpu_pct}%" if d.cpu_pct is not None else "n/a"
    temp = f"{d.temp_c:.0f} °C" if d.temp_c is not None else "temp n/a"
    w = d.wifi
    if w.connected is None:
        wifi = "n/a"
    elif not w.connected:
        wifi = "not connected"
    else:
        wifi = w.ssid or "connected"
        if w.signal_dbm is not None:
            wifi += f" · {w.signal_dbm} dBm"
    battery = f"{d.power.capacity}% ({d.power.label})" if d.power else "n/a"
    if d.used_gb is None or d.limit_gb is None or d.free_gb is None:
        storage = "Storage: n/a"
    else:
        storage = f"Storage: {d.used_gb:.1f} of {d.limit_gb:g} GB used · {d.free_gb:.1f} GB free on the card"
        if d.full:
            storage += " · deleting the oldest clips"
    lines = [f"CPU: {cpu} · {temp}", f"Wi-Fi: {wifi}", f"Battery: {battery}", storage]
    if muted_until:
        lines.append(f"🔕 Muted until {muted_until}")
    return lines


def pinned_text(lines: list[str], alive_hm: str, every_min: int) -> str:
    return "\n".join([f"📌 SentryZero · 🟢 watching · alive {alive_hm}", *lines,
                      f"Updated every {every_min} min. An old time means the camera isn't reporting."])


def stopped_pinned_text(hm: str) -> str:
    return f"📌 SentryZero · 📴 stopped {hm} · not watching"
