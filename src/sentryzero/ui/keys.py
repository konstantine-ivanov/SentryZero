"""Keyboard: turns the CardputerZero's raw key codes into app keys.

- Keys 4, 5, 6, 7, 8 sit right under the screen and work as the five on-screen buttons
  (SOFT1..SOFT5). While typing text (text_mode), they type digits instead.
- ESC is the top-left key, OK is Enter, del is Backspace.
- F / X / Z / C (the keys with arrow labels) are the arrows: up, down, left, right. In menus
  they work without Fn; while typing text they are letters, and Fn + them gives arrows.
- Symbols typed with SYM arrive from the keyboard driver as its own codes (e.g. ':' is 80).
  The map is read from the same file the launcher uses, with the launcher's table as fallback.

KeyDecoder is pure logic (tested on a PC); EvdevKeyboard reads the real device.
"""

from __future__ import annotations

import logging
import select
from dataclasses import dataclass
from pathlib import Path

log = logging.getLogger(__name__)

SOFT1, SOFT2, SOFT3, SOFT4, SOFT5 = "soft1", "soft2", "soft3", "soft4", "soft5"
ESC, OK, UP, DOWN, LEFT, RIGHT, DEL, CHAR = "esc", "ok", "up", "down", "left", "right", "del", "char"
HELP = "help"
SCREENSHOT = "screenshot"

# Standard Linux key codes (linux/input-event-codes.h); evdev isn't installed on PCs.
KEY_ESC, KEY_BACKSPACE, KEY_ENTER, KEY_SPACE = 1, 14, 28, 57
KEY_LEFTSHIFT, KEY_RIGHTSHIFT, KEY_CAPSLOCK = 42, 54, 58
KEY_UP, KEY_LEFT, KEY_RIGHT, KEY_DOWN = 103, 105, 106, 108
KEY_FN = 464
KEY_H, KEY_HELP = 35, 138
KEY_J, KEY_SYSRQ = 36, 99
KEY_F, KEY_X, KEY_Z, KEY_C = 33, 45, 44, 46

_DIGITS = {2: "1", 3: "2", 4: "3", 5: "4", 6: "5", 7: "6", 8: "7", 9: "8", 10: "9", 11: "0"}
_SOFT = {5: SOFT1, 6: SOFT2, 7: SOFT3, 8: SOFT4, 9: SOFT5}          # KEY_4 .. KEY_8
_LETTERS = {code: ch for code, ch in zip(range(16, 26), "qwertyuiop")}
_LETTERS.update({code: ch for code, ch in zip(range(30, 39), "asdfghjkl")})
_LETTERS.update({code: ch for code, ch in zip(range(44, 51), "zxcvbnm")})
_ARROWS = {KEY_UP: UP, KEY_DOWN: DOWN, KEY_LEFT: LEFT, KEY_RIGHT: RIGHT}
_FN_ARROWS = {KEY_F: UP, KEY_X: DOWN, KEY_Z: LEFT, KEY_C: RIGHT}
_REPEATABLE = {UP, DOWN, LEFT, RIGHT, DEL, CHAR}

SYMBOL_MAP_PATH = Path("/usr/share/keymaps/tca8418_keypad_m5stack_keymap.map")

# The launcher's built-in table (CardputerZero/launcher cp0_keyboard_keymap.c).
DEFAULT_SYMBOLS: dict[int, str] = {
    26: "!", 27: "@", 39: "#", 40: "$", 41: "%", 43: "^", 51: "&", 52: "*", 53: "(", 94: ")",
    55: "~", 69: "`", 70: "_", 71: "-", 72: "+", 73: "=", 74: "[", 75: "]", 76: "{", 77: "}",
    79: ";", 80: ":", 81: "'", 82: '"', 83: "<", 85: ">", 86: "\\", 89: "|", 90: ",", 91: ".",
    92: "/", 93: "?",
}

# X keysym names used in the keymap file -> the character they stand for.
_KEYSYM_CHARS = {
    "exclam": "!", "at": "@", "numbersign": "#", "dollar": "$", "percent": "%", "asciicircum": "^",
    "ampersand": "&", "asterisk": "*", "parenleft": "(", "parenright": ")", "asciitilde": "~",
    "grave": "`", "underscore": "_", "minus": "-", "plus": "+", "equal": "=", "bracketleft": "[",
    "bracketright": "]", "braceleft": "{", "braceright": "}", "semicolon": ";", "colon": ":",
    "apostrophe": "'", "quotedbl": '"', "less": "<", "greater": ">", "backslash": "\\", "bar": "|",
    "comma": ",", "period": ".", "slash": "/", "question": "?", "space": " ",
}


@dataclass(frozen=True)
class KeyEvent:
    key: str
    char: str | None = None


def load_symbol_map(path: Path = SYMBOL_MAP_PATH) -> dict[int, str]:
    """The keyboard driver's symbol codes, from the launcher's map file (lines "keycode N = name")."""
    try:
        lines = Path(path).read_text().splitlines()
    except OSError:
        return dict(DEFAULT_SYMBOLS)
    symbols = {}
    for line in lines:
        body = line.split("#", 1)[0].strip()
        parts = body.split()
        if len(parts) == 4 and parts[0] == "keycode" and parts[2] == "=" and parts[1].isdigit():
            char = _KEYSYM_CHARS.get(parts[3])
            if char is not None:
                symbols[int(parts[1])] = char
    return symbols or dict(DEFAULT_SYMBOLS)


class KeyDecoder:
    def __init__(self, symbols: dict[int, str] | None = None):
        self.symbols = dict(DEFAULT_SYMBOLS if symbols is None else symbols)
        self.text_mode = False
        self._fn = False
        self._shift = 0      # how many shift keys are held
        self._caps = False

    def feed(self, code: int, value: int) -> list[KeyEvent]:
        """One raw key event (value 1 = press, 0 = release, 2 = held-down repeat)."""
        if code == KEY_FN:
            self._fn = value != 0
            return []
        if code in (KEY_LEFTSHIFT, KEY_RIGHTSHIFT):
            if value == 1:
                self._shift += 1
            elif value == 0:
                self._shift = max(0, self._shift - 1)
            return []
        if code == KEY_CAPSLOCK:
            if value == 1:
                self._caps = not self._caps
            return []
        if value == 0:
            return []
        event = self._translate(code)
        if event is None or (value == 2 and event.key not in _REPEATABLE):
            return []
        return [event]

    def _translate(self, code: int) -> KeyEvent | None:
        if code == KEY_HELP or (code == KEY_H and self._fn):   # the help key, or fn + H
            return KeyEvent(HELP)
        if code == KEY_SYSRQ or (code == KEY_J and self._fn):   # the screenshot key, or fn + J
            return KeyEvent(SCREENSHOT)
        if code in self.symbols:             # driver symbol codes win, like in the launcher
            return KeyEvent(CHAR, self.symbols[code])
        if code in _FN_ARROWS and (self._fn or not self.text_mode):
            # F / X / Z / C carry the arrow labels. In menus they are arrows even without Fn
            # (letters aren't used there); while typing they are letters unless Fn is held.
            return KeyEvent(_FN_ARROWS[code])
        if code in _ARROWS:
            return KeyEvent(_ARROWS[code])
        if code == KEY_ESC:
            return KeyEvent(ESC)
        if code == KEY_ENTER:
            return KeyEvent(OK)
        if code == KEY_BACKSPACE:
            return KeyEvent(DEL)
        if code == KEY_SPACE:
            return KeyEvent(CHAR, " ")
        if code in _SOFT and not self.text_mode:
            return KeyEvent(_SOFT[code])
        if code in _DIGITS:
            return KeyEvent(CHAR, _DIGITS[code])
        if code in _LETTERS:
            upper = (self._shift > 0) != self._caps
            letter = _LETTERS[code]
            return KeyEvent(CHAR, letter.upper() if upper else letter)
        return None


class EvdevKeyboard:
    """Reads the CardputerZero keyboard (device only: needs python-evdev)."""

    def __init__(self, decoder: KeyDecoder, device_path: str | None = None):
        from evdev import InputDevice, ecodes, list_devices

        self.decoder = decoder
        self._ecodes = ecodes
        path = device_path or self._find(InputDevice, ecodes, list_devices)
        if path is None:
            raise RuntimeError("No keyboard found")
        self._dev = InputDevice(path)

    @staticmethod
    def _find(InputDevice, ecodes, list_devices) -> str | None:
        fallback = None
        for path in list_devices():
            try:
                dev = InputDevice(path)
            except OSError:
                continue
            caps = dev.capabilities().get(ecodes.EV_KEY, [])
            if "tca8418" in dev.name.lower():
                dev.close()
                return path
            if fallback is None and ecodes.KEY_ESC in caps and ecodes.KEY_A in caps:
                fallback = path
            dev.close()
        return fallback

    def poll(self, timeout_s: float) -> list[KeyEvent]:
        try:
            ready, _, _ = select.select([self._dev.fd], [], [], timeout_s)
            if not ready:
                return []
            events = []
            for ev in self._dev.read():
                if ev.type == self._ecodes.EV_KEY:
                    events += self.decoder.feed(ev.code, ev.value)
            return events
        except (OSError, BlockingIOError) as exc:
            log.warning("Keyboard read failed: %s", exc)
            return []

    def close(self) -> None:
        try:
            self._dev.close()
        except OSError:
            pass
