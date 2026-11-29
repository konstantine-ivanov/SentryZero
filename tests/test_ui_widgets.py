from datetime import datetime

import numpy as np
from PIL import ImageDraw

from sentryzero.power import PowerReading
from sentryzero.ui import theme
from sentryzero.ui.status import TopStatus, read_top_status
from sentryzero.ui.widgets import ListItem, draw_list, draw_overlay, draw_soft_keys, draw_top_bar

ST = TopStatus(True, PowerReading(82, "Discharging"), "12:05")


def orange_pixels(img, box):
    region = np.asarray(img.crop(box))
    return int((region == theme.ORANGE).all(axis=-1).sum())


def test_soft_key_lines_sit_over_keys_4_to_8():
    img = theme.new_frame()
    draw_soft_keys(img, ["UP", "DOWN", "OPEN", None, "EXIT"])
    for i, x in enumerate(theme.SOFTKEY_X):
        has_line = img.getpixel((x, 168)) == theme.ORANGE
        assert has_line == (i != 3)


def test_disabled_soft_key_has_no_line():
    img = theme.new_frame()
    draw_soft_keys(img, ["ON", "VIEW", "PHOTO", "DARK", "BACK"], enabled=[True, False, False, True, True])
    assert img.getpixel((theme.SOFTKEY_X[1], 168)) != theme.ORANGE


def test_selected_row_opens_up_and_is_marked_orange():
    img = theme.new_frame()
    items = [ListItem("TEST CAMERA", detail="Live view, nothing recorded"), ListItem("CCTV", "TG OK")]
    draw_list(img, items, selected=0)
    assert orange_pixels(img, (0, theme.TOP_H, 3, theme.TOP_H + theme.EXP_ROW_H)) > 0


def test_list_scrolls_to_keep_selection_visible():
    img = theme.new_frame()
    items = [ListItem(f"ITEM {i}") for i in range(12)]
    assert draw_list(img, items, selected=11) > 0


def test_top_bar_draws_without_error_for_every_status():
    for st in (ST, TopStatus(False, None, "00:00"), TopStatus(None, None, "23:59"), None):
        img = theme.new_frame()
        draw_top_bar(img, "SETUP", st)


def test_wifi_status_from_sysfs(tmp_path):
    (tmp_path / "wlan0").mkdir()
    (tmp_path / "wlan0" / "operstate").write_text("up\n")
    st = read_top_status(tmp_path, power=lambda: None, now=lambda: datetime(2026, 11, 26, 9, 5))
    assert (st.wifi, st.time_text) == (True, "09:05")
    (tmp_path / "wlan0" / "operstate").write_text("down\n")
    assert read_top_status(tmp_path, power=lambda: None).wifi is False
    assert read_top_status(tmp_path / "none", power=lambda: None).wifi is None


def test_cpu_load_from_proc_stat_once_a_second(tmp_path):
    from sentryzero.ui.status import CpuMeter

    stat = tmp_path / "stat"
    t = [0.0]
    stat.write_text("cpu  100 0 100 800 0 0 0 0 0 0\ncpu0 1 2 3 4\n")
    meter = CpuMeter(stat, clock=lambda: t[0])
    assert meter.percent() is None                  # one reading isn't enough for a load
    stat.write_text("cpu  130 0 130 840 0 0 0 0 0 0\n")   # +60 busy, +40 idle: 60%
    t[0] = 0.5
    assert meter.percent() is None                  # not a second yet: the file isn't read again
    t[0] = 1.0
    assert meter.percent() == 60
    stat.write_text("cpu  130 0 130 940 0 0 0 0 0 0\n")   # +100 idle: 0%
    t[0] = 1.5
    assert meter.percent() == 60                    # still the last value
    t[0] = 2.0
    assert meter.percent() == 0
    assert CpuMeter(tmp_path / "missing").percent() is None


def test_top_bar_shows_cpu_load_left_of_wifi(tmp_path):
    st = read_top_status(tmp_path, power=lambda: None, cpu=lambda: 42)
    assert st.cpu_pct == 42
    with_cpu, without = theme.new_frame(), theme.new_frame()
    draw_top_bar(with_cpu, "MENU", TopStatus(True, None, "12:05", cpu_pct=42))
    draw_top_bar(without, "MENU", TopStatus(True, None, "12:05"))
    diff = np.argwhere(np.asarray(with_cpu) != np.asarray(without))
    assert diff.size and diff[:, 1].min() > 100     # drawn on the right side, not over the title


def test_cpu_load_gives_way_to_a_long_title(tmp_path):
    from sentryzero.ui.status import CpuMeter

    (tmp_path / "empty").write_text("")
    assert CpuMeter(tmp_path / "empty").percent() is None
    title = "TELEGRAM REJECTED THE TOKEN"
    with_cpu, without = theme.new_frame(), theme.new_frame()
    draw_top_bar(with_cpu, title, TopStatus(True, PowerReading(100, "Full"), "12:05", cpu_pct=100))
    draw_top_bar(without, title, TopStatus(True, PowerReading(100, "Full"), "12:05"))
    assert np.array_equal(np.asarray(with_cpu), np.asarray(without))


def test_overlay_darkens_and_frames(drawn_texts):
    img = theme.new_frame()
    ImageDraw.Draw(img).rectangle((0, 0, theme.W - 1, theme.H - 1), fill=theme.FG)
    drawn_texts.clear()
    out = draw_overlay(img, "SCREENSHOT SAVED")
    assert 0.30 * theme.FG[0] < out.getpixel((2, 2))[0] < 0.40 * theme.FG[0]
    w = theme.text_width("SCREENSHOT SAVED", 12) + 28
    x0, y0 = (theme.W - w) // 2, (theme.H - 34) // 2
    assert out.getpixel((x0 + 5, y0)) == theme.ORANGE
    assert out.getpixel((x0 + 3, y0 + 3)) == theme.SEL_BG
    (t,) = drawn_texts
    assert (t.text, t.size, t.anchor, t.x, t.y) == ("SCREENSHOT SAVED", 12, "mm", theme.W // 2, theme.H // 2)
