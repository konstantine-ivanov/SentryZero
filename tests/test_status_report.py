from dataclasses import replace
from types import SimpleNamespace

from sentryzero.settings import RecordingSettings
from sentryzero.power import PowerReading
from sentryzero.status_report import (DeviceFacts, count, device_lines, pinned_text, read_device_facts,
                                    session_lines, stopped_pinned_text)
from sentryzero.sysinfo import WifiInfo

FACTS = DeviceFacts(42, 51.2, WifiInfo(True, "HomeWiFi", -58), PowerReading(81, "Charging"), 12.4)


def test_device_lines():
    assert device_lines(FACTS, None) == ["CPU: 42% · 51 °C", "Wi-Fi: HomeWiFi · -58 dBm",
                                         "Battery: 81% (charging)", "Storage: n/a"]
    assert device_lines(DeviceFacts(None, None, WifiInfo(None), None, None), "15:30") == [
        "CPU: n/a · temp n/a", "Wi-Fi: n/a", "Battery: n/a", "Storage: n/a", "🔕 Muted until 15:30"]
    assert device_lines(DeviceFacts(1, 40, WifiInfo(True), None, 1.0), None)[1] == "Wi-Fi: connected"
    assert device_lines(DeviceFacts(1, 40, WifiInfo(False), None, 1.0), None)[1] == "Wi-Fi: not connected"


def test_storage_line():
    f = DeviceFacts(42, 51.2, WifiInfo(True, "Home", -58), None, 12.3, used_gb=3.2, limit_gb=4.0)
    assert device_lines(f, None)[3] == "Storage: 3.2 of 4 GB used · 12.3 GB free on the card"
    assert device_lines(replace(f, full=True), None)[3].endswith(" · deleting the oldest clips")
    assert device_lines(replace(f, used_gb=None), None)[3] == "Storage: n/a"


def test_read_device_facts_measures_once_with_recording(tmp_path):
    clips = tmp_path / "clips"
    clips.mkdir()
    (clips / "20261126-140000.mp4").write_bytes(b"x" * 1000)
    rec = RecordingSettings(clips_dir=clips, storage_limit_gb=4.0, min_free_gb=1.0)
    usage = lambda p: SimpleNamespace(total=10**12, used=0, free=12 * 10**9)
    facts = read_device_facts(clips, power=lambda: None, disk_usage=usage, cpu=lambda: 1, temp=lambda: 40.0,
                              wifi=lambda: WifiInfo(None), recording=rec)
    assert (facts.free_gb, facts.limit_gb, facts.full) == (12.0, 4.0, False)
    assert facts.used_gb == 1000 / 10**9
    plain = read_device_facts(clips, power=lambda: None, disk_usage=usage, cpu=lambda: 1, temp=lambda: 40.0,
                              wifi=lambda: WifiInfo(None))
    assert plain.used_gb is None and plain.limit_gb is None and plain.free_gb == 12.0

    def broken(p):
        raise OSError("no card")
    gone = read_device_facts(clips, power=lambda: None, disk_usage=broken, cpu=lambda: 1, temp=lambda: 40.0,
                             wifi=lambda: WifiInfo(None), recording=rec)
    assert (gone.free_gb, gone.used_gb, gone.limit_gb) == (None, None, None)


def test_session_lines_and_count():
    assert session_lines(True, 8100, 6, 2, ("14:12:05", "person")) == [
        "Armed: yes", "Uptime: 2h 15m", "Clips since start: 6 · person alerts: 2", "Last event: 14:12:05 (person)"]
    assert session_lines(False, 0, 0, 0, None)[3] == "Last event: none"
    assert (count(1, "clip"), count(3, "clip"), count(0, "person alert")) == ("1 clip", "3 clips", "0 person alerts")


def test_pinned_texts():
    assert pinned_text(["Armed: yes"], "14:30", 30) == (
        "📌 SentryZero · 🟢 watching · alive 14:30\nArmed: yes\n"
        "Updated every 30 min. An old time means the camera isn't reporting.")
    assert stopped_pinned_text("15:02") == "📌 SentryZero · 📴 stopped 15:02 · not watching"


def test_read_device_facts_uses_nearest_existing_parent(tmp_path):
    seen = []
    def usage(p):
        seen.append(p)
        class U: free = 12_400_000_000
        return U()
    d = read_device_facts(tmp_path / "a" / "b", power=lambda: None, disk_usage=usage, cpu=lambda: 5,
                          temp=lambda: 40.0, wifi=lambda: WifiInfo(None))
    assert seen == [tmp_path] and d.free_gb == 12.4 and d.cpu_pct == 5 and d.power is None


def test_read_device_facts_free_none_on_oserror(tmp_path):
    def usage(p): raise OSError
    d = read_device_facts(tmp_path, power=lambda: None, disk_usage=usage, cpu=lambda: None,
                          temp=lambda: None, wifi=lambda: WifiInfo(None))
    assert d.free_gb is None


def test_read_device_facts_survives_failing_readers(tmp_path):
    def boom(): raise RuntimeError("x")
    d = read_device_facts(tmp_path, power=lambda: PowerReading(50, "Discharging"), cpu=boom, temp=boom,
                          wifi=boom, disk_usage=lambda p: type("U", (), {"free": 2_000_000_000})())
    assert (d.cpu_pct, d.temp_c, d.wifi) == (None, None, WifiInfo(None))
    assert d.power == PowerReading(50, "Discharging") and d.free_gb == 2.0
