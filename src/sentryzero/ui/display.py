"""Getting pictures onto the screen.

The CardputerZero's screen is a Linux framebuffer (/dev/fb_lcd, 320x170) that takes 16-bit
RGB565 pixels: 5 bits red, 6 bits green, 5 bits blue. We draw with Pillow in normal RGB and
convert each finished frame. MemoryDisplay stands in for the screen in tests.
"""

from __future__ import annotations

import logging
import mmap
import os
import struct
from collections.abc import Mapping
from pathlib import Path

import numpy as np
from PIL import Image

from sentryzero.ui import theme

log = logging.getLogger(__name__)

FBIOGET_VSCREENINFO = 0x4600
FBIOGET_FSCREENINFO = 0x4602
_FIX_FMT = "16sL" + "I" * 6 + "HHHI"


def to_rgb565(img: Image.Image) -> bytes:
    """RGB picture -> RGB565 bytes, little-endian, row by row."""
    a = np.asarray(img.convert("RGB"), dtype=np.uint16)
    packed = ((a[..., 0] >> 3) << 11) | ((a[..., 1] >> 2) << 5) | (a[..., 2] >> 3)
    return packed.astype("<u2").tobytes()


def find_framebuffer(env: Mapping[str, str] = os.environ, dev: Path = Path("/dev"),
                     proc_fb: Path = Path("/proc/fb")) -> str | None:
    """The screen's device, in the launcher's order: $LV_LINUX_FBDEV_DEVICE, fb_lcd, the st7789 entry
    of /proc/fb, then fb0. None when there is no screen."""
    wanted = env.get("LV_LINUX_FBDEV_DEVICE")
    if wanted and Path(wanted).exists():
        return wanted
    if (dev / "fb_lcd").exists():
        return str(dev / "fb_lcd")
    try:
        lines = proc_fb.read_text().splitlines()
    except OSError:
        lines = []
    for line in lines:
        parts = line.split(None, 1)
        if len(parts) == 2 and parts[0].isdigit() and "st7789" in parts[1].lower():
            candidate = dev / f"fb{parts[0]}"
            if candidate.exists():
                return str(candidate)
    if (dev / "fb0").exists():
        return str(dev / "fb0")
    return None


class MemoryDisplay:
    """A pretend screen for tests: keeps every frame shown."""

    def __init__(self):
        self.frames: list[Image.Image] = []
        self.backlight = True

    def show(self, img: Image.Image) -> None:
        self.frames.append(img.copy())

    def set_backlight(self, on: bool) -> bool:
        self.backlight = on
        return True

    def close(self) -> None:
        pass


class Framebuffer:
    """The real screen."""

    def __init__(self, path: str = "/dev/fb_lcd", backlight_dir: Path | None = None):
        import fcntl

        self._fd = os.open(path, os.O_RDWR)
        try:
            var = bytearray(160)
            fcntl.ioctl(self._fd, FBIOGET_VSCREENINFO, var)
            xres, yres, _, _, _, _, bpp = struct.unpack_from("7I", var, 0)
            if (xres, yres, bpp) != (theme.W, theme.H, 16):
                raise RuntimeError(f"Expected a {theme.W}x{theme.H} 16-bit screen, found {xres}x{yres} {bpp}-bit")
            fix = bytearray(struct.calcsize(_FIX_FMT))
            fcntl.ioctl(self._fd, FBIOGET_FSCREENINFO, fix)
            fields = struct.unpack(_FIX_FMT, fix)
            self._size, self._line = fields[2], fields[8]
            self._mm = mmap.mmap(self._fd, self._size, mmap.MAP_SHARED, mmap.PROT_READ | mmap.PROT_WRITE)
        except Exception:
            os.close(self._fd)
            raise
        self._backlight = self._find_backlight(backlight_dir or Path("/sys/class/backlight"))

    @staticmethod
    def _find_backlight(root: Path) -> Path | None:
        """The first backlight switch this user may write to, if any."""
        try:
            for entry in sorted(root.iterdir()):
                switch = entry / "bl_power"
                if switch.exists() and os.access(switch, os.W_OK):
                    return switch
        except OSError:
            pass
        return None

    def show(self, img: Image.Image) -> None:
        data = to_rgb565(img)
        row = theme.W * 2
        if self._line == row:
            self._mm.seek(0)
            self._mm.write(data)
            return
        for y in range(theme.H):
            self._mm.seek(y * self._line)
            self._mm.write(data[y * row:(y + 1) * row])

    def set_backlight(self, on: bool) -> bool:
        """Switch the backlight. False when that isn't possible here (then draw black instead)."""
        if self._backlight is None:
            return False
        try:
            self._backlight.write_text("0" if on else "4")  # bl_power: 0 = on, 4 = off
            return True
        except OSError:
            log.warning("Couldn't switch the backlight at %s", self._backlight)
            return False

    def close(self) -> None:
        try:
            self._mm.close()
        finally:
            os.close(self._fd)
