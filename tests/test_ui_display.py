from PIL import Image

from sentryzero.ui import theme
from sentryzero.ui.display import MemoryDisplay, to_rgb565


def test_rgb565_packs_pure_colours():
    img = Image.new("RGB", (theme.W, theme.H), (255, 0, 0))
    data = to_rgb565(img)
    assert len(data) == theme.W * theme.H * 2
    assert data[:2] == bytes([0x00, 0xF8])          # red = 0xF800, little-endian
    img.putpixel((1, 0), (0, 255, 0))
    img.putpixel((2, 0), (0, 0, 255))
    data = to_rgb565(img)
    assert data[2:4] == bytes([0xE0, 0x07]) and data[4:6] == bytes([0x1F, 0x00])


def test_theme_matches_the_design():
    assert (theme.W, theme.H) == (320, 170)
    assert theme.SOFTKEY_X == (49, 105, 161, 217, 273)
    assert theme.SOFTKEY_Y == 153
    assert (theme.TOP_H, theme.ROW_H, theme.EXP_ROW_H, theme.SOFT_TOP) == (20, 20, 36, 144)
    assert theme.MIN_TEXT_PX == 12
    assert theme.ORANGE == (240, 136, 62)
    frame = theme.new_frame()
    assert frame.size == (320, 170) and frame.getpixel((0, 0)) == theme.BG


def test_font_falls_back_without_dejavu():
    assert theme.font(11) is not None


def test_memory_display_keeps_frames_and_backlight():
    d = MemoryDisplay()
    d.show(theme.new_frame())
    assert len(d.frames) == 1 and d.set_backlight(False) is True and d.backlight is False


# --- finding the screen, in the launcher's order ---

from sentryzero.ui.display import find_framebuffer  # noqa: E402


def _dev(tmp_path, *names):
    dev = tmp_path / "dev"
    dev.mkdir()
    for n in names:
        (dev / n).write_text("")
    return dev


def test_env_device_wins(tmp_path):
    dev = _dev(tmp_path, "fb_lcd", "fb0")
    custom = tmp_path / "custom_fb"
    custom.write_text("")
    got = find_framebuffer({"LV_LINUX_FBDEV_DEVICE": str(custom)}, dev, tmp_path / "proc_fb")
    assert got == str(custom)


def test_a_missing_env_device_falls_back(tmp_path):
    dev = _dev(tmp_path, "fb_lcd")
    got = find_framebuffer({"LV_LINUX_FBDEV_DEVICE": str(tmp_path / "nope")}, dev, tmp_path / "proc_fb")
    assert got == str(dev / "fb_lcd")


def test_fb_lcd_is_preferred(tmp_path):
    dev = _dev(tmp_path, "fb_lcd", "fb0", "fb1")
    proc = tmp_path / "proc_fb"
    proc.write_text("0 vc4drmfb\n1 fb_st7789v\n")
    assert find_framebuffer({}, dev, proc) == str(dev / "fb_lcd")


def test_finds_the_st7789_framebuffer_when_fb_lcd_is_missing(tmp_path):
    dev = _dev(tmp_path, "fb0", "fb1")
    proc = tmp_path / "proc_fb"
    proc.write_text("0 vc4drmfb\n1 fb_st7789v\n")
    assert find_framebuffer({}, dev, proc) == str(dev / "fb1")


def test_falls_back_to_fb0(tmp_path):
    dev = _dev(tmp_path, "fb0")
    proc = tmp_path / "proc_fb"
    proc.write_text("0 vc4drmfb\n")
    assert find_framebuffer({}, dev, proc) == str(dev / "fb0")


def test_no_screen_gives_none(tmp_path):
    dev = _dev(tmp_path)
    assert find_framebuffer({}, dev, tmp_path / "proc_fb") is None


def test_unreadable_proc_fb_is_skipped(tmp_path):
    dev = _dev(tmp_path, "fb0")
    assert find_framebuffer({}, dev, tmp_path / "missing") == str(dev / "fb0")
