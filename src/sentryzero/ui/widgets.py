"""Drawing pieces shared by every screen: the top bar, the five buttons and the list.

The look is "style A" (see theme.py).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

from PIL import Image, ImageDraw, ImageEnhance

from sentryzero.ui import theme
from sentryzero.ui.icons import ICON_PX, draw_icon
from sentryzero.ui.status import TopStatus


OVERLAY_DIM = 0.35      # how bright the screen stays behind a centred note
OVERLAY_H = 34
OVERLAY_PAD_X = 14


def count_text(n: int, word: str) -> str:
    """`1 CLIP`, `2 CLIPS`, `0 CLIPS`: the plural S is added unless n is exactly 1."""
    return f"{n} {word}" if n == 1 else f"{n} {word}S"


@dataclass(frozen=True)
class SoftKey:
    """A soft-key label: the word in white and the value in orange (`word value`, or `value word`)."""
    word: str
    value: str = ""
    value_first: bool = False


@dataclass(frozen=True)
class ListItem:
    title: str
    value: str = ""     # shown on the right
    detail: str = ""    # shown under the title when this item is selected
    detail_color: tuple | None = None   # e.g. ORANGE for a warning like "press del again"
    icon: str | None = None             # name in icons.PATTERNS, drawn left of the title


ICON_X = 12
ICON_TEXT_X = 30


def draw_text_center(img: Image.Image, text: str, y: int, size: int = theme.TEXT_PX, color=theme.FG) -> None:
    """Centred on the screen; y is the top of the text."""
    ImageDraw.Draw(img).text((theme.W // 2, y), text, font=theme.font(size), fill=color, anchor="ma")


def draw_toast(img: Image.Image, text: str) -> None:
    """A one-line orange note just above the buttons."""
    d = ImageDraw.Draw(img)
    d.rectangle((0, theme.TOAST_Y - 8, theme.W - 1, theme.SOFT_TOP - 1), fill=theme.BG)
    d.text((6, theme.TOAST_Y), text, font=theme.font(theme.TEXT_PX), fill=theme.ORANGE, anchor="lm")


def draw_overlay(img: Image.Image, text: str) -> Image.Image:
    """A note in the middle: the screen darkened, a dark panel with a thin orange frame, white text.
    Draws in place and returns img."""
    img.paste(ImageEnhance.Brightness(img).enhance(OVERLAY_DIM))
    d = ImageDraw.Draw(img)
    w = theme.text_width(text, theme.TEXT_PX) + 2 * OVERLAY_PAD_X
    x0, y0 = (theme.W - w) // 2, (theme.H - OVERLAY_H) // 2
    d.rectangle((x0, y0, x0 + w - 1, y0 + OVERLAY_H - 1), fill=theme.SEL_BG, outline=theme.ORANGE)
    d.text((theme.W // 2, theme.H // 2), text, font=theme.font(theme.TEXT_PX), fill=theme.FG, anchor="mm")
    return img


def fit_picture(src_w: int, src_h: int,
                area: tuple[int, int, int, int] = (0, theme.TOP_H, theme.W, theme.SOFT_TOP)) -> tuple[int, int, int, int]:
    """(x, y, w, h) of the whole picture scaled to fit the area (left, top, right, bottom), centred."""
    left, top, right, bottom = area
    aw, ah = right - left, bottom - top
    scale = min(aw / src_w, ah / src_h)
    w, h = round(src_w * scale), round(src_h * scale)
    return left + (aw - w) // 2, top + (ah - h) // 2, w, h


def _wifi_icon(d: ImageDraw.ImageDraw, x: int, y: int, color) -> None:
    """Three arcs and a dot, 12x9 px, top-left at (x, y)."""
    for r in (6, 4, 2):
        d.arc((x + 6 - r, y + 8 - r, x + 6 + r, y + 8 + r), 225, 315, fill=color)
    d.point((x + 6, y + 8), fill=color)


def _battery_icon(d: ImageDraw.ImageDraw, x: int, y: int, percent: int) -> None:
    """Outline 13x7 with a nub, filled in proportion to the charge."""
    d.rectangle((x, y, x + 12, y + 6), outline=theme.FG)
    d.rectangle((x + 13, y + 2, x + 14, y + 4), fill=theme.FG)
    fill = round(10 * max(0, min(100, percent)) / 100)
    if fill:
        d.rectangle((x + 2, y + 2, x + 1 + fill, y + 4), fill=theme.FG)


def draw_top_bar(img: Image.Image, title: str, status: TopStatus | None) -> None:
    d = ImageDraw.Draw(img)
    px = theme.TEXT_PX
    cy = theme.TOP_H // 2
    d.rectangle((0, 0, theme.W - 1, theme.TOP_H - 1), fill=theme.BG)
    d.line((0, theme.TOP_H - 1, theme.W - 1, theme.TOP_H - 1), fill=theme.RULE)
    title = title.upper()
    d.text((6, cy), title, font=theme.font(px), fill=theme.FG, anchor="lm")
    if status is None:
        return
    x = theme.W - 6
    x -= theme.text_width(status.time_text, px)
    d.text((x, cy), status.time_text, font=theme.font(px), fill=theme.FG, anchor="lm")
    if status.battery is not None:
        pct = f"{status.battery.capacity}%"
        x -= theme.text_width(pct, px) + 6
        d.text((x, cy), pct, font=theme.font(px), fill=theme.FG, anchor="lm")
        x -= 19
        _battery_icon(d, x, cy - 3, status.battery.capacity)
    if status.wifi is not None:
        x -= 17
        _wifi_icon(d, x, cy - 6, theme.FG if status.wifi else theme.FAINT)
    if status.cpu_pct is not None:
        cpu = f"CPU {status.cpu_pct}%"
        w = theme.text_width(cpu, px)
        title_end = 6 + theme.text_width(title, px)
        if x - w - 8 >= title_end + 8:          # a long screen title wins over the CPU load
            d.text((x - w - 8, cy), cpu, font=theme.font(px), fill=theme.DIM, anchor="lm")


def draw_soft_keys(img: Image.Image, labels: Sequence[str | SoftKey | None],
                   enabled: Sequence[bool] | None = None) -> None:
    """Up to five labels, each centred on its key (4..8), with a short orange line down to the key."""
    d = ImageDraw.Draw(img)
    px = theme.TEXT_PX
    d.rectangle((0, theme.SOFT_TOP, theme.W - 1, theme.H - 1), fill=theme.BG)
    for i, x in enumerate(theme.SOFTKEY_X):
        label = labels[i] if i < len(labels) else None
        if not label:
            continue
        if isinstance(label, str):
            label = SoftKey(label)
        on = enabled is None or enabled[i]
        word, value = label.word.upper(), label.value.upper()
        first, second = (value, word) if label.value_first else (word, value)
        if second:
            second_dx = theme.text_width(first + " ", px)
            total = second_dx + theme.text_width(second, px)
        else:
            second_dx, total = 0, theme.text_width(first, px)
        left = round(x - total / 2)
        word_color, value_color = (theme.FG, theme.ORANGE) if on else (theme.FAINT, theme.FAINT)
        first_color, second_color = (value_color, word_color) if label.value_first else (word_color, value_color)
        d.text((left, theme.SOFTKEY_Y), first, font=theme.font(px), fill=first_color, anchor="lm")
        if second:
            d.text((left + second_dx, theme.SOFTKEY_Y), second, font=theme.font(px), fill=second_color, anchor="lm")
        if on:
            d.line((x, theme.SOFTKEY_Y + 10, x, theme.H - 1), fill=theme.ORANGE)


def _row_height(item: ListItem, selected: bool) -> int:
    return theme.EXP_ROW_H if selected and item.detail else theme.ROW_H


def draw_list(img: Image.Image, items: Sequence[ListItem], selected: int, top: int = theme.TOP_H + 2,
              bottom: int = theme.SOFT_TOP) -> int:
    """Draw the list; the selected item opens up. Returns the first visible item's index."""
    d = ImageDraw.Draw(img)
    px = theme.TEXT_PX
    has_icons = any(it.icon for it in items)
    title_x = ICON_TEXT_X if has_icons else 12
    detail_x = ICON_TEXT_X if has_icons else 14
    detail_w = theme.W - detail_x - 4 if has_icons else theme.W - 18
    first = 0
    while first < selected and sum(_row_height(items[i], i == selected)
                                   for i in range(first, selected + 1)) > bottom - top:
        first += 1
    y = top
    for i in range(first, len(items)):
        item, sel = items[i], i == selected
        h = _row_height(item, sel)
        if y + h > bottom:
            break
        cy = y + theme.ROW_H // 2
        if sel:
            d.rectangle((0, y, theme.W - 1, y + h - 1), fill=theme.SEL_BG)
            d.rectangle((0, y, 1, y + h - 1), fill=theme.ORANGE)
            d.text((4, cy), "›", font=theme.font(px, bold=True), fill=theme.ORANGE, anchor="lm")
        if has_icons and item.icon:
            draw_icon(img, item.icon, ICON_X, cy - ICON_PX // 2, theme.ORANGE)
        d.text((title_x, cy), item.title.upper(), font=theme.font(px), fill=theme.FG, anchor="lm")
        if item.value:
            d.text((theme.W - 8, cy), item.value.upper(), font=theme.font(px), fill=theme.ORANGE, anchor="rm")
        if sel and item.detail:
            d.text((detail_x, y + theme.ROW_H + 8), theme.clip_text(item.detail, px, detail_w), font=theme.font(px),
                   fill=item.detail_color or theme.DIM, anchor="lm")
        y += h
    return first
