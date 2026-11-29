"""Test tools for the 12 px rule: record every text drawn on a 320x170 image and check it."""

from __future__ import annotations

from dataclasses import dataclass

from PIL import ImageDraw

from sentryzero.ui import theme

ALLOWED_ANCHORS = (None, "la", "ma", "lm", "mm", "rm")

# Screen class names that have a text-rule test; each task adds its screens.
AUDITED: set[str] = {"HelpScreen", "HelpPageScreen", "MenuScreen", "SetupScreen", "DeleteAllScreen",
                      "TelegramScreen", "TokenEntryScreen", "PairingScreen", "CctvScreen",
                      "TelegramProblemScreen", "TestCameraScreen", "RecordedScreen", "PlayerScreen"}


@dataclass(frozen=True)
class Drawn:
    text: str
    size: int | None
    x: float
    y: float
    anchor: str | None
    fill: object = None


def start_recording(monkeypatch) -> list[Drawn]:
    """Wrap ImageDraw.ImageDraw.text once per test and return the list it records into.
    A second call in the same test returns the same list, so fixtures can share it."""
    current = getattr(ImageDraw.ImageDraw.text, "_sz_drawn", None)
    if current is not None:
        return current
    drawn: list[Drawn] = []
    original = ImageDraw.ImageDraw.text

    def recording_text(self, xy, text, fill=None, font=None, anchor=None, *args, **kwargs):
        image = getattr(self, "_image", None)
        size = getattr(image, "size", None) if image is not None else getattr(getattr(self, "im", None), "size", None)
        if size == (theme.W, theme.H):
            drawn.append(Drawn(str(text), getattr(font, "size", None), xy[0], xy[1], anchor, fill))
        return original(self, xy, text, fill, font, anchor, *args, **kwargs)

    recording_text._sz_drawn = drawn
    monkeypatch.setattr(ImageDraw.ImageDraw, "text", recording_text)
    return drawn


def text_box(d: Drawn) -> tuple[float, float, float, float]:
    """(left, top, right, bottom) of the text as drawn."""
    w = theme.text_width(d.text, d.size or 0)
    xa = (d.anchor or "la")[0]
    ya = (d.anchor or "la")[1]
    left = d.x if xa == "l" else d.x - w / 2 if xa == "m" else d.x - w
    top = d.y if ya == "a" else d.y - (d.size or 0) / 2
    return left, top, left + w, top + (d.size or 0)


def _is_toast(d: Drawn) -> bool:
    return d.anchor == "lm" and d.y == theme.TOAST_Y and d.x == 6


def _is_overlay(d: Drawn) -> bool:
    return d.anchor == "mm" and d.x == theme.W // 2 and d.y == theme.H // 2


def assert_text_rules(drawn: list[Drawn]) -> None:
    for d in drawn:
        if d.size is None or d.size < theme.MIN_TEXT_PX:
            raise AssertionError(f"text {d.text!r} is smaller than {theme.MIN_TEXT_PX} px (size {d.size})")
        if d.anchor not in ALLOWED_ANCHORS:
            raise AssertionError(f"text {d.text!r} uses the anchor {d.anchor!r}")
        left, top, right, bottom = text_box(d)
        if left < 0 or top < 0 or right > theme.W or bottom > theme.H:
            raise AssertionError(f"text {d.text!r} leaves the screen: {(left, top, right, bottom)}")

    shown: list[Drawn] = []
    for d in drawn:
        if _is_toast(d):
            # the toast paints a black band over everything it meets
            shown = [e for e in shown
                     if not (text_box(e)[1] < theme.SOFT_TOP and text_box(e)[3] > theme.TOAST_Y - 8)]
        if _is_overlay(d):
            # the centred note darkens and covers the whole screen
            shown = []
        shown.append(d)

    boxes = [(d, text_box(d)) for d in shown if d.text.strip()]
    for i, (a, ba) in enumerate(boxes):
        for b, bb in boxes[i + 1:]:
            if ba[0] < bb[2] and bb[0] < ba[2] and ba[1] < bb[3] and bb[1] < ba[3]:
                raise AssertionError(f"texts {a.text!r} and {b.text!r} overlap: {ba} and {bb}")

    keys: dict[int, list[tuple[float, float, str]]] = {}
    for d, box in boxes:
        if d.anchor == "lm" and d.y == theme.SOFTKEY_Y:
            nearest = min(range(len(theme.SOFTKEY_X)), key=lambda k: abs(theme.SOFTKEY_X[k] - (box[0] + box[2]) / 2))
            keys.setdefault(nearest, []).append((box[0], box[2], d.text))
    extents = {}
    labels = {}
    for k, spans in keys.items():
        left, right = min(s[0] for s in spans), max(s[1] for s in spans)
        extents[k] = (left, right)
        labels[k] = " ".join(s[2] for s in sorted(spans))
        if abs((left + right) / 2 - theme.SOFTKEY_X[k]) > 1:
            raise AssertionError(f"soft key {labels[k]!r} is not centred on x {theme.SOFTKEY_X[k]}: {(left, right)}")
    ordered = sorted(extents)
    for a, b in zip(ordered, ordered[1:]):
        if extents[b][0] - extents[a][1] < 4:
            raise AssertionError(f"soft keys {labels[a]!r} and {labels[b]!r} are closer than 4 px")


def small_texts(drawn: list[Drawn]) -> list[Drawn]:
    """The texts whose size is unknown or under the 12 px minimum."""
    return [d for d in drawn if d.size is None or d.size < theme.MIN_TEXT_PX]


def screen_classes() -> set[type]:
    """Every Screen subclass defined in sentryzero.ui.screens.*"""
    import importlib
    import pkgutil

    from sentryzero.ui import screens
    from sentryzero.ui.screen import Screen

    mods = {importlib.import_module(f"{screens.__name__}.{m.name}").__name__
            for m in pkgutil.iter_modules(screens.__path__)}

    def subclasses(base):
        for sub in base.__subclasses__():
            yield sub
            yield from subclasses(sub)

    return {c for c in subclasses(Screen) if c.__module__ in mods}
