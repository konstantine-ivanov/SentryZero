"""Command line: sentryzero setup | pair | run | app | fetch-model | benchmark."""

from __future__ import annotations

import argparse
import logging
import os
import signal
import sys
import time
from pathlib import Path
from typing import Callable

from sentryzero import __version__
from sentryzero.bot import CommandRouter
from sentryzero.migrate import move_old_folders
from sentryzero.pairing import PairingCodes
from sentryzero.settings import DEFAULT_CONFIG_PATH, Settings, SettingsError, load_settings
from sentryzero.state import State, StateError, StateStore
from sentryzero.telegram import TelegramAuthError, TelegramClient, TelegramConflict, TelegramError

log = logging.getLogger("sentryzero")


class _SetupActions:
    """What the bot can do while setup is running: only pairing matters."""

    def __init__(self, store: StateStore, state: State):
        self.store, self.state = store, state

    def arm(self) -> None:
        self.state = self.store.update(lambda s: setattr(s, "armed", True))

    def disarm(self) -> None:
        self.state = self.store.update(lambda s: setattr(s, "armed", False))

    def snapshot(self):
        return None

    def status_text(self) -> str:
        return "SentryZero is being set up."

    def mute(self, minutes: int) -> str:
        return self.status_text()

    def unmute(self) -> str:
        return self.status_text()

    def authorized_chats(self) -> set[int]:
        return set(self.state.chat_ids)

    def add_chat(self, chat_id: int) -> None:
        def add(s):
            if chat_id not in s.chat_ids:
                s.chat_ids.append(chat_id)

        self.state = self.store.update(add)


def run_setup(store: StateStore, make_client: Callable[[str], TelegramClient], pairing: PairingCodes,
              input_fn: Callable[[str], str] = input, print_fn: Callable[[str], None] = print,
              max_polls: int = 40) -> bool:
    """Ask for the bot token (if needed), then pair one more Telegram chat. True on success."""
    state = store.load()
    client, me = None, None
    if state.bot_token:
        candidate = make_client(state.bot_token)
        try:
            me = candidate.get_me()
            client = candidate
        except TelegramAuthError:
            print_fn("The saved bot token no longer works.")
        except TelegramError as exc:
            print_fn(f"Couldn't reach Telegram: {exc}")
            return False

    tries = 0
    while client is None:
        if tries == 3:
            print_fn("Giving up for now. Run setup again when you have the token.")
            return False
        tries += 1
        token = input_fn("Paste your bot token from @BotFather: ").strip()
        candidate = make_client(token)
        try:
            me = candidate.get_me()
        except TelegramAuthError:
            print_fn("That token didn't work. Copy it again from @BotFather.")
            continue
        except TelegramError as exc:
            print_fn(f"Couldn't reach Telegram: {exc}")
            return False
        client = candidate
        state = store.update(lambda s: setattr(s, "bot_token", token))

    print_fn(f"Bot OK: @{(me or {}).get('username', '?')}")
    before = set(state.chat_ids)
    code = pairing.open()
    print_fn(f"Send this to your bot in Telegram:  /pair {code}")
    print_fn("Waiting for your message (up to 10 minutes)...")

    actions = _SetupActions(store, state)
    router = CommandRouter(pairing, actions)
    offset = None
    for _ in range(max_polls):
        try:
            updates = client.get_updates(offset=offset, timeout_s=15)
        except TelegramConflict:
            print_fn("SentryZero is already running and reading the bot's messages. Stop it first.")
            return False
        except TelegramError as exc:
            log.warning("Telegram unreachable (%s); still waiting", exc)
            time.sleep(1)
            continue
        for update in updates:
            offset = update["update_id"] + 1
            for reply in router.handle_update(update):
                try:
                    if reply.text is not None:
                        client.send_message(reply.chat_id, reply.text)
                except TelegramError as exc:
                    log.warning("Couldn't reply: %s", exc)
        if set(actions.state.chat_ids) - before:
            print_fn("Paired! This chat will get the alerts. Start the camera with: sentryzero run")
            return True
    pairing.close()
    print_fn("No pairing message arrived. Run setup again when you're ready.")
    return False


CAMERA_BUSY_TEXT = ("⚠️ Camera busy or missing (is another camera app, or another SentryZero, running?). "
                    "SentryZero didn't start.")
CAMERA_START_TEXT = "⚠️ The camera opened but couldn't start. SentryZero didn't start."


def stop_like_ctrl_c(signum, frame) -> None:
    """Signal handler: when the app or its terminal is closed, finish the clip like Ctrl+C does."""
    raise KeyboardInterrupt


def install_stop_signals(sig=signal) -> None:
    """Stop cleanly (clip finished, "stopped" message sent) instead of dying on the spot when:

    - SIGTERM: the app is closed, or `kill` is used;
    - SIGHUP: the terminal or SSH session it runs in is closed (Linux only; Windows has no SIGHUP).
    """
    for name in ("SIGTERM", "SIGHUP"):
        if hasattr(sig, name):
            sig.signal(getattr(sig, name), stop_like_ctrl_c)


def pick_source(choice: str, picamera_ok: Callable[[], bool]) -> str:
    """Which camera code to use: "picamera" (CardputerZero camera) or "opencv" (webcams)."""
    if choice == "auto":
        return "picamera" if picamera_ok() else "opencv"
    return choice


def picamera_available() -> bool:
    """True when picamera2 is installed and finds a camera (a CardputerZero with its camera)."""
    try:
        from picamera2 import Picamera2

        return bool(Picamera2.global_camera_info())
    except Exception:
        return False


def report_camera_problem(store: StateStore, client, busy: bool = True) -> None:
    """Tell the paired chats the camera couldn't be used, once until it works again.

    busy: it couldn't be opened (in use, or missing) rather than failing after it opened.
    Starting it again and again while another app holds the camera then doesn't repeat the message.
    """
    state = store.load()
    if state.camera_alerted:
        return
    text = CAMERA_BUSY_TEXT if busy else CAMERA_START_TEXT
    for chat_id in state.chat_ids:
        try:
            client.send_message(chat_id, text)
        except TelegramError as exc:
            log.warning("Couldn't report the camera problem to chat %s: %s", chat_id, exc)
    store.update(lambda s: setattr(s, "camera_alerted", True))


def clear_camera_problem(store: StateStore) -> None:
    """The camera opened, so a later problem gets reported again."""
    state = store.load()
    if state.camera_alerted:
        store.update(lambda s: setattr(s, "camera_alerted", False))


def run_settings(settings: Settings) -> Settings:
    """`sentryzero run` follows the Setup screen's still-alive interval (ui.json), nothing else."""
    from dataclasses import replace

    from sentryzero.ui_settings import UiSettingsStore

    ui = UiSettingsStore(settings.state_path.with_name("ui.json")).load()
    return replace(settings, alerts=replace(settings.alerts, still_alive_min=ui.still_alive_min))


def _cmd_run(settings: Settings, store: StateStore) -> int:
    settings = run_settings(settings)
    state = store.load()
    if not state.bot_token or not state.chat_ids:
        print('Run "sentryzero setup" first.')
        return 2
    from sentryzero.person import ModelError, NanoDetPersonDetector, ensure_model
    from sentryzero.service import Service

    try:
        model = ensure_model(settings.person.model_path)
    except ModelError as exc:
        print(exc)
        return 2
    cam, rec = settings.camera, settings.recording
    client = TelegramClient(state.bot_token)
    recorder = None
    if pick_source(cam.source, picamera_available) == "picamera":
        from sentryzero.picamera import CameraError, PiCameraSource, pyav_mp4_output
        from sentryzero.recorder import HardwareClipRecorder

        try:
            source = PiCameraSource(cam.width, cam.height, cam.fps, cam.min_fps, cam.flip, rec.pre_roll_s,
                                    rec.bitrate_kbps)
        except CameraError as exc:
            print(exc)
            report_camera_problem(store, client, busy=exc.busy)
            return 1
        clear_camera_problem(store)
        recorder = HardwareClipRecorder(source.preroll, rec.clips_dir, pyav_mp4_output)
    else:
        from sentryzero.capture import OpenCVCapture

        source = OpenCVCapture(cam.device, cam.width, cam.height, cam.fps)
    from sentryzero.power import read_power

    detector = NanoDetPersonDetector(model, settings.person.confidence)
    install_stop_signals()
    return Service(settings, store, source, detector, client, recorder=recorder, power=read_power).run()


def _cmd_fetch_model(settings: Settings) -> int:
    from sentryzero.person import ModelError, ensure_model

    try:
        print(f"Model ready: {ensure_model(settings.person.model_path)}")
        return 0
    except ModelError as exc:
        print(exc)
        return 2


def _cmd_benchmark(settings: Settings, image: Path | None, runs: int) -> int:
    import cv2
    import numpy as np

    from sentryzero.person import NanoDetPersonDetector, ensure_model

    detector = NanoDetPersonDetector(ensure_model(settings.person.model_path), settings.person.confidence)
    if image is not None:
        frame = cv2.imread(str(image))
        if frame is None:
            print(f"Couldn't read {image}")
            return 2
    else:
        frame = np.random.default_rng(0).integers(0, 256, (720, 1280, 3), dtype=np.uint8)
    detector.detect(frame)  # warm-up
    start = time.perf_counter()
    for _ in range(runs):
        detector.detect(frame)
    print(f"NanoDet: {(time.perf_counter() - start) / runs * 1000:.0f} ms per detection")
    return 0


def configure_logging(verbose: bool) -> None:
    level = logging.DEBUG if verbose else logging.INFO
    logging.basicConfig(level=level, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger().setLevel(level)
    # urllib3 logs every request URL at DEBUG, and Telegram URLs contain the bot token.
    logging.getLogger("urllib3").setLevel(logging.WARNING)


# Why the screen app ends the process by hand: Python's own cleanup after the camera
# library was used takes 2 s or more, while the launcher kills the app 3 s after
# SIGTERM. By the time run_app returns, every screen has stopped, clips are finished
# and state is saved; skipping the cleanup only skips freeing memory that the OS
# frees anyway. Tests replace _end_process.
_end_process = os._exit


def _end_now(code: int) -> None:
    logging.shutdown()
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.flush()
        except Exception:
            pass
    _end_process(code)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="sentryzero", description="SentryZero backup security camera")
    parser.add_argument("--version", action="version", version=f"sentryzero {__version__}")
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG_PATH, help="settings file (TOML)")
    parser.add_argument("-v", "--verbose", action="store_true", help="show debug messages")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("setup", help="enter the bot token and pair your Telegram chat")
    sub.add_parser("pair", help="pair another Telegram chat (stop the camera first)")
    sub.add_parser("run", help="start the camera")
    sub.add_parser("app", help="the on-screen app (CardputerZero)")
    sub.add_parser("fetch-model", help="download the person detection model")
    bench = sub.add_parser("benchmark", help="measure how fast person detection runs here")
    bench.add_argument("--image", type=Path, help="photo to test with (default: random noise)")
    bench.add_argument("--runs", type=int, default=20)
    args = parser.parse_args(argv)

    configure_logging(args.verbose)
    for line in move_old_folders(Path.home(), config=args.config):
        log.log(logging.WARNING if line.startswith("Couldn't") else logging.INFO, "%s", line)
    try:
        settings = load_settings(args.config)
        store = StateStore(settings.state_path)
        if args.command in ("setup", "pair"):
            return 0 if run_setup(store, TelegramClient, PairingCodes()) else 1
        if args.command == "run":
            return _cmd_run(settings, store)
        if args.command == "app":
            from sentryzero.ui.app import exit_note, run_app
            code = run_app(settings, store)
            logging.getLogger("sentryzero.ui.app").info(exit_note())
            _end_now(code)
            return code  # only reached when _end_process is replaced (tests)
        if args.command == "fetch-model":
            return _cmd_fetch_model(settings)
        return _cmd_benchmark(settings, args.image, args.runs)
    except (SettingsError, StateError) as exc:
        print(exc)
        return 2
