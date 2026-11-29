import pytest

from sentryzero.power import PowerReading
from sentryzero.ui import theme
from sentryzero.ui.status import TopStatus
from sentryzero.ui.widgets import (ListItem, SoftKey, draw_list, draw_soft_keys, draw_toast, draw_top_bar,
                                   fit_picture)
from text_rules import Drawn, assert_text_rules, text_box


def test_text_width_estimates_dejavu_without_the_font(monkeypatch):
    monkeypatch.setattr(theme, "FONT_PATHS", {False: "/missing/a.ttf", True: "/missing/b.ttf"})
    assert theme.text_width("ABCDEFGHIJ", 12) == 73


def test_clip_text_cuts_with_an_ellipsis():
    clipped = theme.clip_text("A" * 60, 12, 100)
    assert clipped.endswith("…") and theme.text_width(clipped, 12) <= 100
    assert theme.clip_text("SHORT", 12, 100) == "SHORT"


def test_fit_picture_letterboxes_16_9():
    assert fit_picture(1280, 720) == (50, 20, 220, 124)
    assert fit_picture(640, 480) == (77, 20, 165, 124)
    assert fit_picture(1920, 480) == (0, 42, 320, 80)


def test_soft_keys_are_centred_at_y_153(drawn_texts):
    img = theme.new_frame()
    draw_soft_keys(img, ["UP", "DOWN", "OPEN", None, "EXIT"])
    assert len(drawn_texts) == 4
    xs = [x for i, x in enumerate(theme.SOFTKEY_X) if i != 3]
    for d, x in zip(drawn_texts, xs):
        left, _, right, _ = text_box(d)
        assert (d.anchor, d.y) == ("lm", 153)
        assert abs((left + right) / 2 - x) <= 1
    assert_text_rules(drawn_texts)


def test_soft_key_word_is_white_and_value_orange(drawn_texts):
    img = theme.new_frame()
    draw_soft_keys(img, [SoftKey("PRS", "ON"), SoftKey("FPS", "15", value_first=True)])
    word, value, value2, word2 = drawn_texts
    assert (word.text, word.fill) == ("PRS", theme.FG)
    assert (value.text, value.fill) == ("ON", theme.ORANGE) and value.x > word.x
    assert (value2.text, value2.fill) == ("15", theme.ORANGE)
    assert (word2.text, word2.fill) == ("FPS", theme.FG) and value2.x < word2.x
    assert_text_rules(drawn_texts)


def test_disabled_soft_key_is_all_grey_without_a_line(drawn_texts):
    img = theme.new_frame()
    draw_soft_keys(img, [SoftKey("A", "1"), SoftKey("B", "2")], enabled=[True, False])
    assert [d.fill for d in drawn_texts[2:]] == [theme.FAINT, theme.FAINT]
    assert img.getpixel((105, 168)) != theme.ORANGE
    assert img.getpixel((49, 168)) == theme.ORANGE


def test_list_titles_white_values_orange_and_five_rows_fit(drawn_texts):
    img = theme.new_frame()
    draw_list(img, [ListItem(f"ROW {i}", "VAL", "detail") for i in range(10)], selected=0)
    titles = [d for d in drawn_texts if d.text.startswith("ROW")]
    assert [d.text for d in titles] == [f"ROW {i}" for i in range(5)]
    assert all(d.fill == theme.FG for d in titles)
    values = [d for d in drawn_texts if d.text == "VAL"]
    assert len(values) == 5 and all(d.fill == theme.ORANGE for d in values)
    assert_text_rules(drawn_texts)


def test_long_list_detail_is_clipped(drawn_texts):
    img = theme.new_frame()
    draw_list(img, [ListItem("ROW", "V", "x" * 60)], selected=0)
    detail = [d for d in drawn_texts if d.text.startswith("x")][0]
    assert detail.text.endswith("…")
    assert_text_rules(drawn_texts)


def test_toast_is_12px_above_the_keys(drawn_texts):
    draw_toast(theme.new_frame(), "SOMETHING WENT WRONG")
    (toast,) = drawn_texts
    assert (toast.size, toast.anchor, toast.y) == (12, "lm", theme.TOAST_Y)
    assert text_box(toast)[3] <= theme.SOFT_TOP


def test_rules_catch_small_overlapping_and_offscreen_text():
    bad = [
        [Drawn("TINY", 11, 10, 50, "la", None)],
        [Drawn("ONE", 12, 10, 50, "la", None), Drawn("TWO", 12, 12, 52, "la", None)],
        [Drawn("EDGE", 12, 315, 50, "la", None)],
    ]
    for case in bad:
        with pytest.raises(AssertionError):
            assert_text_rules(case)


def test_rules_catch_a_bad_anchor_and_off_centre_or_close_soft_keys():
    off_centre = Drawn("UP", 12, 40, 153, "lm", None)    # centre 47.5 vs 49
    w7, w8 = theme.text_width("A" * 7, 12), theme.text_width("B" * 8, 12)
    gap = (105 - w8 / 2) - (49 + w7 / 2)
    assert 0 <= gap < 4, gap                               # not overlapping, but closer than 4 px
    close = [Drawn("A" * 7, 12, round(49 - w7 / 2), 153, "lm", None), Drawn("B" * 8, 12, round(105 - w8 / 2), 153, "lm", None)]
    for case, name in (([Drawn("BASE", 12, 10, 50, "ls", None)], "BASE"), ([off_centre], "UP"),
                            (close, "closer than 4 px")):
        with pytest.raises(AssertionError, match=name):
            assert_text_rules(case)


def test_toast_covers_earlier_text_in_its_band():
    toast = Drawn("SOMETHING WENT WRONG", 12, 6, theme.TOAST_Y, "lm", None)
    assert_text_rules([Drawn("OLD", 12, 40, 134, "lm", None), toast])          # covered by the toast
    assert_text_rules([Drawn("ABOVE", 12, 40, 120, "lm", None), toast])        # outside the band, no overlap
    with pytest.raises(AssertionError, match="overlap"):                       # drawn after the toast: still counts
        assert_text_rules([toast, Drawn("OLD", 12, 40, 134, "lm", None)])


def test_top_bar_title_and_status_follow_the_rules(drawn_texts):
    draw_top_bar(theme.new_frame(), "SENTRYZERO",
                 TopStatus(True, PowerReading(100, "Full"), "23:59", cpu_pct=100))
    assert len(drawn_texts) == 4
    assert_text_rules(drawn_texts)


def test_a_centred_overlay_covers_earlier_texts():
    note = Drawn("SCREENSHOT SAVED", 12, theme.W // 2, theme.H // 2, "mm", None)
    assert_text_rules([Drawn("OLD", 12, theme.W // 2 - 20, theme.H // 2 - 6, "la", None), note])


def test_rules_still_catch_overlap_without_an_overlay():
    a = Drawn("ONE", 12, 100, 80, "la", None)
    b = Drawn("TWO", 12, 105, 82, "la", None)
    with pytest.raises(AssertionError, match="overlap"):
        assert_text_rules([a, b])
    off = Drawn("MID", 12, theme.W // 2 + 1, theme.H // 2, "mm", None)    # not exactly the centre: no cover
    with pytest.raises(AssertionError, match="overlap"):
        assert_text_rules([Drawn("OLD", 12, theme.W // 2 - 20, theme.H // 2 - 6, "la", None), off])
