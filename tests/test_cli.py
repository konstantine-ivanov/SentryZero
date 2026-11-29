import importlib.util

import pytest

from sentryzero.cli import (CAMERA_BUSY_TEXT, CAMERA_START_TEXT, clear_camera_problem, install_stop_signals, main,
                          pick_source, picamera_available, report_camera_problem, run_setup, stop_like_ctrl_c)
from sentryzero.pairing import PairingCodes
from sentryzero.state import State, StateStore
from sentryzero.telegram import TelegramAuthError, TelegramError


class FixedRng:
    def randrange(self, n):
        return 123456


class FakeClient:
    def __init__(self, token, updates):
        self.token = token
        self.updates = updates
        self.messages = []

    def get_me(self):
        if self.token == "bad":
            raise TelegramAuthError("rejected")
        return {"username": "MyCamBot"}

    def get_updates(self, offset=None, timeout_s=30):
        return self.updates.pop(0) if self.updates else []

    def send_message(self, chat_id, text):
        self.messages.append((chat_id, text))

    def send_photo(self, chat_id, jpeg, caption=""):
        pass


def pair_update():
    return [{"update_id": 1, "message": {"chat": {"id": 42}, "text": "/pair 123456"}}]


def run(tmp_path, inputs, updates):
    store = StateStore(tmp_path / "state.json")
    clients = []

    def make_client(token):
        clients.append(FakeClient(token, updates))
        return clients[-1]

    printed = []
    ok = run_setup(store, make_client, PairingCodes(rng=FixedRng()), input_fn=lambda prompt: inputs.pop(0),
                   print_fn=printed.append, max_polls=5)
    return ok, store.load(), printed, clients


def test_setup_saves_token_and_pairs(tmp_path):
    ok, state, printed, clients = run(tmp_path, ["123:abc"], [[], pair_update()])
    assert ok is True
    assert state == State("123:abc", [42], True)
    assert "Send this to your bot in Telegram:  /pair 123456" in printed
    assert (42, "✅ Paired. You'll get alerts here. Send /help for commands.") in clients[-1].messages


def test_setup_retries_bad_token(tmp_path):
    ok, state, printed, _ = run(tmp_path, ["bad", "123:abc"], [pair_update()])
    assert ok is True and state.bot_token == "123:abc"
    assert "That token didn't work. Copy it again from @BotFather." in printed


def test_setup_gives_up_without_pairing(tmp_path):
    ok, state, _, _ = run(tmp_path, ["123:abc"], [])
    assert ok is False and state.chat_ids == [] and state.bot_token == "123:abc"


def test_main_help_exits_zero():
    with pytest.raises(SystemExit) as info:
        main(["--help"])
    assert info.value.code == 0


def test_run_without_setup_says_so(tmp_path, capsys):
    cfg = tmp_path / "c.toml"
    cfg.write_text(f'state_path = "{(tmp_path / "state.json").as_posix()}"\n')
    assert main(["--config", str(cfg), "run"]) == 2
    assert 'Run "sentryzero setup" first.' in capsys.readouterr().out


def test_verbose_logging_never_shows_http_urls_with_the_token():
    import logging

    from sentryzero.cli import configure_logging

    configure_logging(verbose=True)
    assert logging.getLogger("sentryzero").isEnabledFor(logging.DEBUG)
    assert not logging.getLogger("urllib3.connectionpool").isEnabledFor(logging.DEBUG)


@pytest.mark.parametrize("choice, available, picked", [
    ("auto", True, "picamera"), ("auto", False, "opencv"),
    ("picamera", False, "picamera"), ("opencv", True, "opencv"),
])
def test_pick_source(choice, available, picked):
    assert pick_source(choice, lambda: available) == picked


def test_no_picamera_on_a_pc():
    if importlib.util.find_spec("picamera2"):
        pytest.skip("picamera2 is installed here (the device)")
    assert picamera_available() is False


def test_busy_camera_is_reported_once_until_it_works_again(tmp_path):
    store = StateStore(tmp_path / "state.json")
    store.save(State("123:abc", [42, 7], True))
    client = FakeClient("123:abc", [])
    report_camera_problem(store, client)
    report_camera_problem(store, client)
    assert client.messages == [(42, CAMERA_BUSY_TEXT), (7, CAMERA_BUSY_TEXT)]
    clear_camera_problem(store)
    report_camera_problem(store, client)
    assert len(client.messages) == 4


def test_busy_camera_report_survives_no_internet(tmp_path):
    class Offline(FakeClient):
        def send_message(self, chat_id, text):
            raise TelegramError("offline")

    store = StateStore(tmp_path / "state.json")
    store.save(State("123:abc", [42], True))
    report_camera_problem(store, Offline("123:abc", []))
    assert store.load().camera_alerted is True


class FakeSignal:
    """Stands in for the signal module: records which handlers get installed."""

    def __init__(self, with_sighup=True):
        self.SIGTERM = 15
        if with_sighup:
            self.SIGHUP = 1
        self.installed = []

    def signal(self, number, handler):
        self.installed.append((number, handler))


def test_closing_the_app_or_the_ssh_window_stops_cleanly():
    # SIGTERM: the app is closed. SIGHUP: the terminal or SSH session it runs in is closed.
    sig = FakeSignal()
    install_stop_signals(sig)
    assert sig.installed == [(15, stop_like_ctrl_c), (1, stop_like_ctrl_c)]


def test_windows_has_no_sighup():
    sig = FakeSignal(with_sighup=False)
    install_stop_signals(sig)
    assert sig.installed == [(15, stop_like_ctrl_c)]


def test_start_failure_is_reported_as_what_it_is(tmp_path):
    store = StateStore(tmp_path / "state.json")
    store.save(State("123:abc", [42], True))
    client = FakeClient("123:abc", [])
    report_camera_problem(store, client, busy=False)
    assert client.messages == [(42, CAMERA_START_TEXT)]


def test_stop_signal_stops_like_ctrl_c():
    # The launcher (or `kill`) stops the app with SIGTERM; it must finish the clip like Ctrl+C does.
    with pytest.raises(KeyboardInterrupt):
        stop_like_ctrl_c(15, None)


def test_there_is_no_background_service_command():
    # SentryZero only runs while its app is open (the user's choice, 2026-11-26).
    with pytest.raises(SystemExit):
        main(["service", "install"])


def test_mute_and_unmute_during_setup_just_say_it_is_being_set_up(tmp_path):
    # A phone that is already paired may send /mute while setup pairs another one: no crash, no change.
    from sentryzero.bot import CommandRouter
    from sentryzero.cli import _SetupActions

    store = StateStore(tmp_path / "state.json")
    store.save(State("123:abc", [42], True))
    router = CommandRouter(PairingCodes(), _SetupActions(store, store.load()))
    for text in ("/mute 30m", "/unmute"):
        replies = router.handle_update({"update_id": 1, "message": {"chat": {"id": 42}, "text": text}})
        assert [r.text for r in replies] == ["SentryZero is being set up."]
    assert store.load() == State("123:abc", [42], True)


def test_run_settings_takes_still_alive_from_ui_json(tmp_path):
    from dataclasses import replace

    from sentryzero.cli import run_settings
    from sentryzero.settings import Settings
    from sentryzero.ui_settings import UiSettings, UiSettingsStore

    settings = replace(Settings(), state_path=tmp_path / "state.json")
    assert run_settings(settings).alerts.still_alive_min == 30
    UiSettingsStore(tmp_path / "ui.json").save(UiSettings(still_alive_min=0, person_pct=70))
    out = run_settings(settings)
    assert out.alerts.still_alive_min == 0 and out.person == settings.person


# --- the app command ends the process at once (Python's cleanup after camera use outlasts the launcher's 3 s) ---

def _app_cfg(tmp_path):
    cfg = tmp_path / "c.toml"
    cfg.write_text(f'state_path = "{(tmp_path / "state.json").as_posix()}"\n')
    return cfg


def _quiet_start(monkeypatch):
    import sentryzero.cli as cli
    monkeypatch.setattr(cli, "move_old_folders", lambda *a, **k: [])


def test_app_ends_the_process_at_once_after_a_clean_stop(tmp_path, monkeypatch):
    import logging

    import sentryzero.cli as cli
    import sentryzero.ui.app as ui_app
    _quiet_start(monkeypatch)
    events = []
    monkeypatch.setattr(ui_app, "run_app", lambda settings, store: 7)
    monkeypatch.setattr(ui_app, "exit_note", lambda: "Exiting; still running: nothing")

    class Spy(logging.Handler):
        def emit(self, record):
            events.append(("log", record.getMessage()))

    spy = Spy()
    logger = logging.getLogger("sentryzero.ui.app")
    logger.addHandler(spy)
    logger.setLevel(logging.INFO)
    monkeypatch.setattr(cli.logging, "shutdown", lambda: events.append(("shutdown",)))
    monkeypatch.setattr(cli, "_end_process", lambda code: events.append(("end", code)))
    try:
        main(["--config", str(_app_cfg(tmp_path)), "app"])
    finally:
        logger.removeHandler(spy)
    assert [e for e in events if e[0] == "end"] == [("end", 7)]
    assert events.index(("log", "Exiting; still running: nothing")) < events.index(("shutdown",)) < events.index(("end", 7))


def test_app_exception_propagates_without_a_hard_exit(tmp_path, monkeypatch):
    import sentryzero.cli as cli
    import sentryzero.ui.app as ui_app
    _quiet_start(monkeypatch)
    ended = []

    def boom(settings, store):
        raise RuntimeError("screen broke")

    monkeypatch.setattr(ui_app, "run_app", boom)
    monkeypatch.setattr(cli, "_end_process", lambda code: ended.append(code))
    with pytest.raises(RuntimeError):
        main(["--config", str(_app_cfg(tmp_path)), "app"])
    assert ended == []


def test_other_commands_return_normally_and_never_hard_exit(tmp_path, monkeypatch):
    import sentryzero.cli as cli
    _quiet_start(monkeypatch)
    ended = []
    monkeypatch.setattr(cli, "_end_process", lambda code: ended.append(code))
    monkeypatch.setattr(cli, "_cmd_run", lambda settings, store: 3)
    monkeypatch.setattr(cli, "_cmd_fetch_model", lambda settings: 4)
    monkeypatch.setattr(cli, "run_setup", lambda *a, **k: True)
    cfg = str(_app_cfg(tmp_path))
    assert main(["--config", cfg, "run"]) == 3
    assert main(["--config", cfg, "fetch-model"]) == 4
    assert main(["--config", cfg, "setup"]) == 0
    assert ended == []
