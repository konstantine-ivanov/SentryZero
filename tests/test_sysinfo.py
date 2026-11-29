import subprocess

import pytest

from sentryzero.sysinfo import WifiInfo, read_ssid, read_temperature_c, read_wifi


def test_temperature_from_millidegrees(tmp_path):
    p = tmp_path / "temp"; p.write_text("51234\n")
    assert read_temperature_c(p) == pytest.approx(51.234)
    assert read_temperature_c(tmp_path / "missing") is None


def test_read_wifi_up_with_signal_and_name(tmp_path):
    (tmp_path / "wlan0").mkdir(); (tmp_path / "wlan0" / "operstate").write_text("up\n")
    w = tmp_path / "wireless"
    w.write_text("Inter-| sta-|   Quality        |\n face | tus | link level noise |\n"
                 " wlan0: 0000   54.  -58.  -256        0      0      0      0     12        0\n")
    assert read_wifi(tmp_path, w, ssid=lambda: "HomeWiFi") == WifiInfo(True, "HomeWiFi", -58)


def test_read_wifi_down_and_missing(tmp_path):
    assert read_wifi(tmp_path, tmp_path / "none", ssid=lambda: "x") == WifiInfo(None)
    (tmp_path / "wlan0").mkdir(); (tmp_path / "wlan0" / "operstate").write_text("down\n")
    assert read_wifi(tmp_path, tmp_path / "none", ssid=lambda: "x") == WifiInfo(False)


def test_read_wifi_without_ssid_tools_or_signal(tmp_path):
    (tmp_path / "wlan0").mkdir(); (tmp_path / "wlan0" / "operstate").write_text("up\n")
    def run(*a, **k): raise FileNotFoundError
    assert read_wifi(tmp_path, tmp_path / "none", ssid=lambda: read_ssid(run=run)) == WifiInfo(True)


def test_read_ssid_tries_the_tools_in_order():
    calls = []
    def run(cmd, **kw):
        calls.append(cmd[0])
        if cmd[0] == "iwgetid": raise FileNotFoundError
        return subprocess.CompletedProcess(cmd, 0, stdout="Connected to aa:bb\n\tSSID: HomeWiFi\n", stderr="")
    assert read_ssid(run=run) == "HomeWiFi" and calls == ["iwgetid", "iw"]


def test_read_ssid_nmcli_and_timeout_and_none():
    nmcli = []
    def run(cmd, **kw):
        if cmd[0] == "iwgetid": raise subprocess.TimeoutExpired(cmd, 1)
        if cmd[0] == "iw": return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="")
        nmcli.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, stdout="no:Other\nyes:Home Net\n", stderr="")
    assert read_ssid(run=run) == "Home Net"
    # the saved list only: a Wi-Fi scan (when the list is older than 30 s) would hold up /status
    assert nmcli == [["nmcli", "-t", "-f", "active,ssid", "dev", "wifi", "list", "--rescan", "no"]]
    def none(cmd, **kw): return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
    assert read_ssid(run=none) is None


def test_read_ssid_survives_undecodable_output():
    def run(cmd, **kw):
        assert kw.get("errors") == "replace"
        if cmd[0] == "iwgetid": raise UnicodeDecodeError("utf-8", b"\xff", 0, 1, "bad")
        return subprocess.CompletedProcess(cmd, 0, stdout="\tSSID: Caf\ufffd\n", stderr="")
    assert read_ssid(run=run) == "Caf\ufffd"


def test_read_wifi_survives_failing_ssid(tmp_path):
    (tmp_path / "wlan0").mkdir(); (tmp_path / "wlan0" / "operstate").write_text("up\n")
    def boom(): raise RuntimeError("x")
    assert read_wifi(tmp_path, tmp_path / "none", ssid=boom) == WifiInfo(True)
