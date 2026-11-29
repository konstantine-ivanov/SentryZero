import numpy as np
import pytest

from sentryzero.ui import theme
from sentryzero.ui.icon import render_icon


def _close(pixel, colour, tolerance=8):
    return all(abs(int(a) - int(b)) <= tolerance for a, b in zip(pixel[:3], colour[:3]))


def test_icon_is_rgba_with_a_transparent_background():
    img = render_icon(256)
    assert img.mode == "RGBA" and img.size == (256, 256)
    for xy in [(0, 0), (128, 13), (123, 102), (128, 243)]:
        assert img.getpixel(xy)[3] == 0, xy


def test_icon_draws_logo_d():
    img = render_icon(256)
    for xy, colour in [
        ((41, 41), theme.ORANGE),  # frame corner
        ((182, 77), theme.ORANGE),  # REC dot
        ((123, 76), theme.FG),  # top of the head ring
        ((123, 159), theme.FG),  # middle of the shoulders
    ]:
        pixel = img.getpixel(xy)
        assert pixel[3] >= 250, xy
        assert _close(pixel, colour), (xy, pixel)


@pytest.mark.parametrize("size", [100, 128, 256, 512])
def test_icon_renders_at_launcher_and_store_sizes(size):
    img = render_icon(size)
    assert img.size == (size, size)
    pixels = np.asarray(img)
    near_orange = (np.abs(pixels[..., :3].astype(int) - theme.ORANGE).max(axis=-1) <= 8) & (pixels[..., 3] >= 250)
    assert near_orange.any()
