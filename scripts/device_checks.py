"""Device facts the screen app depends on. Run on the CardputerZero with nothing else using the camera:

    <checkout>/.venv/bin/python <checkout>/scripts/device_checks.py

Prints one line per check. Kept in the repo so the checks can be repeated after OS updates.
"""

from __future__ import annotations

import gc
import os
import struct
import sys
import traceback
from pathlib import Path

CYCLES = 5


def check_camera_new_instance() -> str:
    from sentryzero.picamera import PiCameraSource

    for i in range(CYCLES):
        src = PiCameraSource(1280, 720, 15, 5, False, 5, 2000)
        frames = sum(src.read() is not None for _ in range(10))
        src.close()
        del src
        gc.collect()
        if frames < 10:
            return f"FAIL: cycle {i + 1} read only {frames}/10 frames"
    return f"OK: {CYCLES} cycles of new Picamera2 + close + gc.collect"


def check_camera_shared_instance() -> str:
    from picamera2 import Picamera2

    cam = Picamera2()
    try:
        for i in range(CYCLES):
            cfg = cam.create_video_configuration(main={"size": (1280, 720), "format": "YUV420"},
                                                 lores={"size": (640, 360), "format": "YUV420"},
                                                 sensor={"output_size": (1640, 1232)})
            cam.configure(cfg)
            cam.start()
            for _ in range(10):
                cam.capture_array("lores")
            cam.stop()
        return f"OK: {CYCLES} cycles of one Picamera2 reconfigured"
    finally:
        cam.close()


def check_screen() -> str:
    import fcntl

    fd = os.open("/dev/fb_lcd", os.O_RDONLY)
    try:
        buf = bytearray(160)
        fcntl.ioctl(fd, 0x4600, buf)
        xres, yres, _, _, _, _, bpp = struct.unpack_from("7I", buf, 0)
        return f"{xres}x{yres} {bpp} bpp"
    finally:
        os.close(fd)


def check_backlight() -> str:
    root = Path("/sys/class/backlight")
    if not root.exists():
        return "none (no /sys/class/backlight)"
    out = []
    for entry in sorted(root.iterdir()):
        for name in ("bl_power", "brightness"):
            f = entry / name
            if f.exists():
                out.append(f"{f} writable={os.access(f, os.W_OK)} value={f.read_text().strip()}")
    return "; ".join(out) or "no switches found"


def check_keymap() -> str:
    path = Path("/usr/share/keymaps/tca8418_keypad_m5stack_keymap.map")
    if not path.exists():
        return "map file missing (built-in table will be used)"
    lines = [l.strip() for l in path.read_text().splitlines() if l.strip() and not l.strip().startswith("#")]
    return f"{len(lines)} entries: " + " | ".join(lines)


def check_font() -> str:
    p = Path("/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf")
    return f"{p} exists={p.exists()}"


def check_input() -> str:
    names = []
    for dev in sorted(Path("/sys/class/input").glob("event*")):
        try:
            names.append(f"{dev.name}={(dev / 'device' / 'name').read_text().strip()}")
        except OSError:
            pass
    return ", ".join(names)


def main() -> int:
    checks = [("screen", check_screen), ("backlight", check_backlight), ("keymap", check_keymap),
              ("font", check_font), ("input", check_input)]
    for name, fn in checks:
        try:
            print(f"[{name}] {fn()}", flush=True)
        except Exception as exc:
            print(f"[{name}] ERROR {exc}", flush=True)
    try:
        result = check_camera_new_instance()
    except Exception as exc:
        result = f"FAIL: {exc}"
        traceback.print_exc()
    print(f"[camera-new] {result}", flush=True)
    if not result.startswith("OK"):
        try:
            print(f"[camera-shared] {check_camera_shared_instance()}", flush=True)
        except Exception as exc:
            print(f"[camera-shared] FAIL: {exc}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
