from ui_fakes import fake_ctx

from sentryzero.power import PowerReading
from sentryzero.ui import keys
from sentryzero.ui.help_text import HELP_TEXT_W, TOPICS, topic, wrap
from sentryzero.ui.keys import KeyEvent
from sentryzero.ui.screen import POP
from sentryzero.ui.screens.help import HelpPageScreen, HelpScreen
from sentryzero.ui.status import TopStatus
from sentryzero.ui.theme import text_width
from text_rules import assert_text_rules, screen_classes


def K(k):
    return KeyEvent(k)


def status():
    return TopStatus(True, PowerReading(100, "Full"), "23:59", cpu_pct=100)


def test_topics_in_order():
    assert [t.key for t in TOPICS] == ["start", "watch", "testcam", "keys", "telegram", "clips", "privacy"]
    assert topic("testcam").title == "TEST CAMERA"


def test_every_help_line_fits_the_screen():
    assert HELP_TEXT_W == 308
    for t in TOPICS:
        for line in wrap(t.text):
            assert text_width(line, 12) <= 308, line


def test_wrap_splits_a_word_longer_than_a_line():
    lines = wrap("X" * 100)
    assert len(lines) > 1
    assert all(text_width(line, 12) <= 308 for line in lines)
    assert "".join(lines) == "X" * 100


def test_wrap_keeps_paragraph_breaks():
    assert wrap("a\n\nb") == ["a", "", "b"]


def test_help_texts_are_plain():
    for t in TOPICS:
        for s in (t.title, t.text):
            assert all(ord(c) < 0x1F000 for c in s)
            assert "CCTV" not in s


def test_help_list_opens_a_topic_and_back_closes(tmp_path):
    s = HelpScreen()
    s.enter(fake_ctx(tmp_path))
    s.on_key(K(keys.DOWN))
    s.on_key(K(keys.DOWN))
    nav = s.on_key(K(keys.OK))
    assert nav.kind == "push" and isinstance(nav.screen, HelpPageScreen) and nav.screen.title == "TEST CAMERA"
    assert s.on_key(K(keys.ESC)) == POP
    assert s.on_key(K(keys.HELP)) == POP


def test_help_page_scrolls_and_stops_at_the_ends(tmp_path):
    p = HelpPageScreen("watch")
    p.enter(fake_ctx(tmp_path))
    assert len(p.lines) > 6
    p.on_key(K(keys.UP))
    assert p.first == 0 and p.soft_enabled()[0] is False and p.soft_enabled()[1] is True
    for _ in range(len(p.lines)):
        p.on_key(K(keys.DOWN))
    assert p.first == len(p.lines) - 6
    assert p.soft_enabled()[1] is False and p.soft_enabled()[0] is True


def test_help_page_back_and_help_key_close_it(tmp_path):
    p = HelpPageScreen("start")
    p.enter(fake_ctx(tmp_path))
    for k in (keys.SOFT5, keys.ESC, keys.HELP):
        assert p.on_key(K(k)) == POP


def test_help_screens_follow_text_rules(tmp_path, drawn_texts):
    ctx = fake_ctx(tmp_path)

    def check(screen):
        drawn_texts.clear()
        screen.render(status())
        assert drawn_texts
        assert_text_rules(drawn_texts)

    s = HelpScreen()
    s.enter(ctx)
    for i in range(len(TOPICS)):
        s.selected = i
        check(s)
    for t in TOPICS:
        p = HelpPageScreen(t.key)
        p.enter(ctx)
        check(p)
        p.first = max(0, len(p.lines) - 6)
        check(p)


def test_every_screen_has_a_help_page():
    found = screen_classes()
    assert found
    for cls in found:
        if cls in (HelpScreen, HelpPageScreen):
            assert cls.help_topic is None
        else:
            assert cls.help_topic in {t.key for t in TOPICS}, cls.__name__


def test_keys_page_names_fn_j():
    keys_topic = next(t for t in TOPICS if t.key == "keys")
    assert "fn + J: save a screenshot." in keys_topic.text
