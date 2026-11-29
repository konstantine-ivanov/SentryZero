"""The look of the app ("style A", approved 2026-11-26): sizes, colours and fonts.

Black and white with one orange accent (the same orange as the F4-F8 labels on the keys),
a monospace font, uppercase labels. All sizes are real screen pixels (320x170).
"""

from __future__ import annotations

from functools import lru_cache
from math import ceil
from pathlib import Path

from PIL import Image, ImageFont

W, H = 320, 170
TOP_H = 20        # top bar: screen name, Wi-Fi, battery, time
ROW_H = 20        # one list row
EXP_ROW_H = 36    # the selected row, opened up with its detail line
SOFT_TOP = 144    # the content area is y 20..143; the soft-key row starts here
SOFT_H = H - SOFT_TOP     # bottom bar: the five button labels (so H - SOFT_H is SOFT_TOP)

MIN_TEXT_PX = 12  # no text on the screen is smaller than this
TEXT_PX = 12
BIG_PX = 18
TOAST_Y = 136     # centre line of the toast text

# Keys 4, 5, 6, 7, 8 sit right under the screen; these are their centres in screen pixels.
SOFTKEY_X = (49, 105, 161, 217, 273)
SOFTKEY_Y = 153   # centre line of the soft-key labels

# DejaVu Sans Mono's advance width in em (1233 / 2048); every glyph has this width.
MONO_ADVANCE = 1233 / 2048

BG = (0, 0, 0)
FG = (230, 230, 230)
DIM = (136, 136, 136)
FAINT = (85, 85, 85)
RULE = (51, 51, 51)
SEL_BG = (28, 28, 28)
ORANGE = (240, 136, 62)

FONT_PATHS = {
    False: "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
    True: "/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf",
}


@lru_cache(maxsize=None)
def font(size: int, bold: bool = False) -> ImageFont.ImageFont:
    """DejaVu Sans Mono on the device; Pillow's built-in font where it isn't installed (PCs)."""
    try:
        return ImageFont.truetype(FONT_PATHS[bold], size)
    except OSError:
        return ImageFont.load_default(size)


def new_frame() -> Image.Image:
    return Image.new("RGB", (W, H), BG)


def text_width(text: str, size: int, bold: bool = False) -> int:
    """Width of `text` in px. Without the DejaVu file (PCs) Pillow's fallback font is not
    monospace, so the width is estimated from DejaVu Sans Mono's advance instead."""
    if Path(FONT_PATHS[bold]).exists():
        return ceil(font(size, bold).getlength(text))
    return ceil(len(text) * MONO_ADVANCE * size)


def clip_text(text: str, size: int, max_w: int, bold: bool = False) -> str:
    """The text unchanged if it fits, else its longest start plus an ellipsis that fits."""
    if text_width(text, size, bold) <= max_w:
        return text
    for n in range(len(text) - 1, -1, -1):
        cut = text[:n] + "…"
        if text_width(cut, size, bold) <= max_w:
            return cut
    return "…"
