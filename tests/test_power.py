import pytest

from sentryzero.power import PowerMonitor, PowerReading, read_power

LOW = "🪫 Battery low · {}%. Plug in USB power."
LOST = "🔌 External power lost · battery {}%"
BACK = "🔌 External power back · battery {}%"


def supply(root, name, type_, **files):
    d = root / name
    d.mkdir(parents=True)
    (d / "type").write_text(type_ + "\n")
    for key, value in files.items():
        (d / key).write_text(f"{value}\n")


def test_reads_the_battery_and_ignores_other_supplies(tmp_path):
    supply(tmp_path, "usb", "USB", online=1)
    supply(tmp_path, "bq27220-0", "Battery", capacity=82, status="Discharging")
    reading = read_power(tmp_path)
    assert reading == PowerReading(82, "Discharging")
    assert reading.external_power is False and reading.label == "on battery"


def test_no_battery_reads_none(tmp_path):
    assert read_power(tmp_path) is None
    assert read_power(tmp_path / "missing") is None


@pytest.mark.parametrize("status, external, label", [
    ("Charging", True, "charging"), ("Full", True, "on external power"),
    ("Not charging", True, "on external power"), ("Discharging", False, "on battery"),
])
def test_external_power_comes_from_the_battery_status(status, external, label):
    r = PowerReading(50, status)
    assert (r.external_power, r.label) == (external, label)


def test_first_reading_is_only_a_baseline():
    assert PowerMonitor(20).update(PowerReading(80, "Discharging")) == []


def test_power_lost_and_back_are_reported_once_each():
    m = PowerMonitor(20)
    m.update(PowerReading(80, "Charging"))
    assert m.update(PowerReading(80, "Discharging")) == [LOST.format(80)]
    assert m.update(PowerReading(79, "Discharging")) == []
    assert m.update(PowerReading(79, "Full")) == [BACK.format(79)]


def test_low_battery_warns_once_until_charged():
    m = PowerMonitor(20)
    assert m.update(PowerReading(25, "Discharging")) == []
    assert m.update(PowerReading(20, "Discharging")) == [LOW.format(20)]
    assert m.update(PowerReading(19, "Discharging")) == []
    assert m.update(PowerReading(19, "Charging")) == [BACK.format(19)]
    assert m.update(PowerReading(19, "Discharging")) == [LOST.format(19), LOW.format(19)]


def test_low_battery_while_plugged_in_is_quiet():
    assert PowerMonitor(20).update(PowerReading(10, "Charging")) == []


def test_missing_reading_changes_nothing():
    m = PowerMonitor(20)
    m.update(PowerReading(80, "Charging"))
    assert m.update(None) == []
    assert m.update(PowerReading(80, "Discharging")) == [LOST.format(80)]
