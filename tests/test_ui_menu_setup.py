import subprocess
import sys

from text_rules import assert_text_rules
from ui_fakes import fake_ctx

from sentryzero.ui import keys
from sentryzero.ui.keys import KeyEvent
from sentryzero.power import PowerReading
from sentryzero.ui.screen import EXIT, POP, STAY
from sentryzero.ui.screens.help import HelpScreen
from sentryzero.ui.screens.menu import HINT_TEXT, MenuScreen
from sentryzero.ui.screens.setup import STORAGE_LIMIT, WATCH_MODE, DeleteAllScreen, SetupScreen
from sentryzero.state import State
from sentryzero.telegram_health import TelegramHealth
from sentryzero.ui.screens.setup import TELEGRAM
from sentryzero.ui.screens.telegram_setup import PairingScreen, TelegramScreen
from sentryzero.ui.status import TopStatus


def K(k):
    return KeyEvent(k)


def test_menu_items_and_navigation(tmp_path):
    m = MenuScreen()
    m.enter(fake_ctx(tmp_path))
    assert [i.title for i in m.items()] == ["TEST CAMERA", "START WATCH", "SETUP", "RECORDED", "HELP"]
    assert m.items()[0].detail == "Live view, nothing recorded"
    assert m.items()[1].detail == "Records clips, alerts your phone"
    assert m.items()[4].detail == "Keys, Telegram, clips, privacy"
    m.on_key(K(keys.SOFT2))
    m.on_key(K(keys.DOWN))
    assert m.selected == 2
    m.selected = 4
    m.on_key(K(keys.DOWN))
    assert m.selected == 0
    m.on_key(K(keys.UP))
    assert m.selected == 4


def test_short_esc_never_exits_the_menu(tmp_path):
    m = MenuScreen()
    m.enter(fake_ctx(tmp_path))
    for _ in range(5):
        assert m.on_key(K(keys.ESC)) == STAY
    assert m.on_key(K(keys.SOFT5)) == EXIT


def test_short_esc_shows_the_hold_hint_for_3_seconds(tmp_path):
    now = [10.0]
    m = MenuScreen()
    m.enter(fake_ctx(tmp_path, clock=lambda: now[0]))
    assert m.overlay_text() is None
    m.on_key(K(keys.ESC))
    now[0] = 12.9
    assert m.overlay_text() == HINT_TEXT
    now[0] = 13.1
    assert m.overlay_text() is None
    m.on_key(K(keys.ESC))                              # another ESC restarts the 3 s
    now[0] = 16.0
    assert m.overlay_text() == HINT_TEXT


def test_menu_render_no_longer_draws_the_hint(tmp_path, drawn_texts):
    m = MenuScreen()
    m.enter(fake_ctx(tmp_path, clock=lambda: 10.0))
    m.on_key(K(keys.ESC))
    drawn_texts.clear()
    m.render(None)
    assert not [d for d in drawn_texts if d.text == HINT_TEXT]


def test_menu_hint_is_a_centred_overlay(tmp_path, drawn_texts):
    from ui_fakes import FakeKeyboard
    from sentryzero.ui.app import App
    from sentryzero.ui.display import MemoryDisplay
    from sentryzero.ui import theme

    now = [10.0]
    app = App(fake_ctx(tmp_path, clock=lambda: now[0]), MenuScreen(), MemoryDisplay(),
              FakeKeyboard([K(keys.ESC)]), status=lambda: None, clock=lambda: now[0])
    drawn_texts.clear()
    app.step()
    (hint,) = [d for d in drawn_texts if d.text == HINT_TEXT]
    assert (hint.anchor, hint.x, hint.y, hint.size) == ("mm", theme.W // 2, theme.H // 2, 12)
    assert not [d for d in drawn_texts if d.y == theme.TOAST_Y]
    now[0] = 13.1
    app._dirty = True
    drawn_texts.clear()
    app.step()
    assert not [d for d in drawn_texts if d.text == HINT_TEXT]


def test_help_item_opens_the_help_list(tmp_path):
    m = MenuScreen()
    m.enter(fake_ctx(tmp_path))
    for _ in range(4):
        m.on_key(K(keys.DOWN))
    nav = m.on_key(K(keys.OK))
    assert nav.kind == "push" and isinstance(nav.screen, HelpScreen)


def test_menu_follows_text_rules(tmp_path, drawn_texts):
    status = TopStatus(True, PowerReading(100, "Full"), "23:59", cpu_pct=100)
    now = [10.0]
    for health in ("OK", "NOT_SET"):
        for clips in (0, 123):
            m = MenuScreen()
            m.enter(fake_ctx(tmp_path / f"{health}{clips}", health=health, clips=clips, clock=lambda: now[0]))
            for hint in (False, True):
                if hint:
                    m.on_key(K(keys.ESC))
                for sel in range(5):
                    m.selected = sel
                    drawn_texts.clear()
                    m.render(status)
                    shown = {d.text for d in drawn_texts}
                    assert {"TEST CAMERA", "START WATCH", "SETUP", "RECORDED", "HELP"} <= shown
                    assert (m.overlay_text() == HINT_TEXT) == hint
                    assert_text_rules(drawn_texts)


def test_overlay_follows_text_rules(tmp_path, drawn_texts):
    from sentryzero.ui.widgets import draw_overlay

    m = MenuScreen()
    m.enter(fake_ctx(tmp_path, clock=lambda: 10.0))
    m.on_key(K(keys.ESC))
    for text in (m.overlay_text(), "SCREENSHOT SAVED", "SCREENSHOT FAILED"):
        drawn_texts.clear()
        draw_overlay(m.render(None), text)
        assert_text_rules(drawn_texts)


def test_menu_shows_telegram_state_and_clip_count(tmp_path):
    ctx = fake_ctx(tmp_path, health="NOT_SET", clips=3)
    m = MenuScreen()
    m.enter(ctx)
    assert (m.items()[1].value, m.items()[3].value) == ("NO TG", "3")
    m.render(None)


def test_setup_change_saves_immediately(tmp_path):
    ctx = fake_ctx(tmp_path)
    s = SetupScreen()
    s.enter(ctx)
    s.on_key(K(keys.DOWN))                       # MOTION SENSITIVITY
    s.on_key(K(keys.SOFT3))
    assert ctx.ui_store.load().sensitivity == "HIGH"
    s.render(None)
    assert s.on_key(K(keys.ESC)) == POP


def test_delete_all_needs_del_twice(tmp_path):
    ctx = fake_ctx(tmp_path, clips=2)
    d = DeleteAllScreen()
    d.enter(ctx)
    d.on_key(K(keys.DEL))
    assert len(list(ctx.settings.recording.clips_dir.glob("*.mp4"))) == 2
    d.on_key(K(keys.DEL))
    assert list(ctx.settings.recording.clips_dir.glob("*.mp4")) == []
    d.render(None)


def test_screens_never_load_opencv_or_the_camera():
    code = ("import sys; import sentryzero.ui.app, sentryzero.ui.screens.menu, sentryzero.ui.screens.setup,"
            " sentryzero.ui.screens.telegram_setup, sentryzero.ui.screens.recorded, sentryzero.ui.screens.testcam, sentryzero.ui.icons;"
            "print('cv2' in sys.modules, 'picamera2' in sys.modules, 'sentryzero.service' in sys.modules)")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True).stdout
    assert out.strip() == "False False False"


def test_preview_speed_steps_5_10_15(tmp_path):
    ctx = fake_ctx(tmp_path)
    s = SetupScreen()
    s.enter(ctx)
    titles = [i.title for i in s.items()]
    s.selected = titles.index("PREVIEW SPEED")
    assert s.items()[s.selected].value == "5 FPS"
    s.on_key(K(keys.OK))
    assert ctx.ui_store.load().preview_fps == 10
    s.on_key(K(keys.OK))
    s.on_key(K(keys.OK))
    assert ctx.ui_store.load().preview_fps == 5
    s.on_key(K(keys.UP))
    s.selected = len(titles) - 1
    s.on_key(K(keys.DOWN))                        # wraps around the longer list
    assert s.selected == 0


def test_still_alive_row_steps_and_saves(tmp_path):
    ctx = fake_ctx(tmp_path)
    s = SetupScreen()
    s.enter(ctx)
    titles = [i.title for i in s.items()]
    assert len(titles) == 10 and titles[-4:] == ["STILL-ALIVE MSG", "WATCH MODE", "STORAGE LIMIT", "STORAGE"]
    s.selected = titles.index("STILL-ALIVE MSG")
    assert s.items()[s.selected].value == "30 MIN"
    assert s.items()[s.selected].detail == "Pinned Telegram status: how often"
    for shown, saved in (("60 MIN", 60), ("120 MIN", 120), ("OFF", 0), ("15 MIN", 15)):
        s.on_key(K(keys.OK))
        assert s.items()[s.selected].value == shown and ctx.ui_store.load().still_alive_min == saved
    s.render(None)


def test_storage_limit_row_steps_and_saves(tmp_path):
    ctx = fake_ctx(tmp_path, clips=2)                # two 1000-byte clips
    s = SetupScreen()
    s.enter(ctx)
    s.selected = STORAGE_LIMIT
    item = s.items()[STORAGE_LIMIT]
    assert (item.title, item.value, item.detail) == ("STORAGE LIMIT", "4 GB", "0.0 GB used · oldest deleted past this")
    s.on_key(K(keys.SOFT3))
    assert ctx.ui_store.load().storage_limit_mb == 8000 and s.items()[STORAGE_LIMIT].value == "8 GB"


def test_changing_the_limit_deletes_nothing(tmp_path):
    ctx = fake_ctx(tmp_path, clips=2)
    s = SetupScreen()
    s.enter(ctx)
    s.selected = STORAGE_LIMIT
    for _ in range(7):                                # all the way round, through 500 MB
        s.on_key(K(keys.SOFT3))
    assert len(list((tmp_path / "clips").glob("*.mp4"))) == 2


def test_storage_limit_500_mb_text(tmp_path):
    ctx = fake_ctx(tmp_path)
    s = SetupScreen()
    s.enter(ctx)
    s.selected = STORAGE_LIMIT
    for _ in range(4):                                # 4000 -> 8000 -> 16000 -> 32000 -> 500
        s.on_key(K(keys.SOFT3))
    assert ctx.ui_store.load().storage_limit_mb == 500 and s.items()[STORAGE_LIMIT].value == "500 MB"


def test_watch_mode_shows_people_and_saves_person(tmp_path):
    ctx = fake_ctx(tmp_path)
    s = SetupScreen()
    s.enter(ctx)
    s.selected = WATCH_MODE
    item = s.items()[WATCH_MODE]
    assert (item.title, item.value, item.detail) == ("WATCH MODE", "MOTION", "Any movement starts a recording")
    s.on_key(K(keys.SOFT3))
    assert ctx.ui_store.load().record_on == "PERSON"
    item = s.items()[WATCH_MODE]
    assert (item.value, item.detail) == ("PEOPLE", "People only; people on screens count")
    s.on_key(K(keys.SOFT3))
    assert ctx.ui_store.load().record_on == "MOTION"


def test_setup_follows_text_rules(tmp_path, drawn_texts):
    for token in (True, False):
        ctx = fake_ctx(tmp_path / f"t{token}", clips=3)
        if token:
            ctx.store.save(State("123:abc", [7, 8], True))
        s = SetupScreen()
        s.enter(ctx)
        for sel in range(10):
            s.selected = sel
            drawn_texts.clear()
            s.render(TopStatus(True, PowerReading(100, "Full"), "23:59", cpu_pct=100))
            assert_text_rules(drawn_texts)


def test_delete_all_follows_text_rules(tmp_path, drawn_texts):
    d = DeleteAllScreen()
    d.enter(fake_ctx(tmp_path, clips=2))
    for presses in (0, 1, 2):
        for _ in range(1 if presses else 0):
            d.on_key(K(keys.DEL))
        if presses == 2:
            d.on_key(K(keys.DEL))
        drawn_texts.clear()
        d.render(None)
        assert_text_rules(drawn_texts)
    assert d.deleted == 2


def test_long_bot_name_and_chat_list_stay_on_screen(tmp_path, drawn_texts):
    ctx = fake_ctx(tmp_path)
    ctx.health.health = TelegramHealth("OK", "b" * 32)
    ctx.store.save(State("123:abc", [1234567890123 + i for i in range(5)], True))
    s = SetupScreen()
    s.enter(ctx)
    s.selected = TELEGRAM
    drawn_texts.clear()
    s.render(None)
    assert_text_rules(drawn_texts)
    assert any(d.text.endswith("…") and d.text.startswith("Bot @") for d in drawn_texts)
    t = TelegramScreen()
    t.enter(ctx)
    t.selected = 2
    drawn_texts.clear()
    t.render(None)
    assert_text_rules(drawn_texts)
    assert any(d.text.endswith("…") and d.text.startswith("1234567890123") for d in drawn_texts)
    p = PairingScreen()
    p.enter(fake_ctx_threadless(ctx))
    drawn_texts.clear()
    p.render(None)
    assert_text_rules(drawn_texts)
    assert any(d.text == "TO @" + "b" * 32 for d in drawn_texts)      # 36 characters still fit in 12 px
    p.leave()


def fake_ctx_threadless(ctx):
    ctx.threaded = False
    return ctx


def test_delete_all_uses_singular_for_one_clip(tmp_path, drawn_texts):
    for n, ask, done in ((1, "DELETE ALL 1 CLIP?", "DELETED 1 CLIP"), (2, "DELETE ALL 2 CLIPS?", "DELETED 2 CLIPS")):
        d = DeleteAllScreen()
        d.enter(fake_ctx(tmp_path / str(n), clips=n))
        drawn_texts.clear()
        d.render(None)
        assert ask in [t.text for t in drawn_texts]
        d.on_key(K(keys.DEL))
        d.on_key(K(keys.DEL))
        drawn_texts.clear()
        d.render(None)
        assert_text_rules(drawn_texts)
        assert done in [t.text for t in drawn_texts]


def test_count_text():
    from sentryzero.ui.widgets import count_text
    assert count_text(1, "CLIP") == "1 CLIP"
    assert count_text(2, "CLIP") == "2 CLIPS"
    assert count_text(0, "ALERT") == "0 ALERTS"
