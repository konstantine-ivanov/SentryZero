from PIL import Image

from text_rules import assert_text_rules, text_box
from ui_fakes import fake_ctx

from sentryzero.ui import theme
from sentryzero.ui.icons import ICON_PX, PATTERNS, draw_icon
from sentryzero.ui.screens.menu import ITEM_ICONS, ITEMS, MenuScreen
from sentryzero.ui.widgets import ListItem, draw_list

ORANGE = theme.ORANGE


def _menu_image(tmp_path, selected):
    m = MenuScreen()
    m.enter(fake_ctx(tmp_path))
    m.selected = selected
    return m.render(None)


def _orange_cells(img, x0, y0):
    return {(c, r) for r in range(ICON_PX) for c in range(ICON_PX)
            if img.getpixel((x0 + c, y0 + r))[:3] == ORANGE}


def _hash_cells(name):
    return {(c, r) for r, row in enumerate(PATTERNS[name]) for c, ch in enumerate(row) if ch == "#"}


def test_every_icon_is_a_12px_pattern():
    assert set(PATTERNS) == {"camera", "eye", "sliders", "clip", "help"}
    assert ICON_PX == 12
    for name, rows in PATTERNS.items():
        assert len(rows) == 12, name
        assert all(len(r) == 12 and set(r) <= {"#", "."} for r in rows), name
        assert any("#" in r for r in rows), name
    assert len(ITEM_ICONS) == len(ITEMS)
    assert all(n in PATTERNS for n in ITEM_ICONS)


def test_draw_icon_paints_only_the_pattern_pixels():
    for name, rows in PATTERNS.items():
        img = Image.new("RGB", (20, 20), (0, 0, 0))
        draw_icon(img, name, 4, 4, ORANGE)
        for y in range(20):
            for x in range(20):
                inside = 4 <= x < 16 and 4 <= y < 16
                want = ORANGE if inside and rows[y - 4][x - 4] == "#" else (0, 0, 0)
                assert img.getpixel((x, y)) == want, (name, x, y)


def test_menu_draws_each_icon_in_orange_in_its_column(tmp_path):
    for selected, centres in ((0, (32, 68, 88, 108, 128)), (2, (32, 52, 72, 108, 128))):
        img = _menu_image(tmp_path, selected)
        for i, cy in enumerate(centres):
            assert _orange_cells(img, 12, cy - 6) == _hash_cells(ITEM_ICONS[i]), (selected, i)


def test_menu_names_start_after_the_icons(tmp_path, drawn_texts):
    drawn_texts.clear()
    _menu_image(tmp_path, 0)
    titles = [d for d in drawn_texts if d.text in {t for t, _ in ITEMS}]
    assert len(titles) == 5
    assert all(d.x == 30 and d.anchor == "lm" for d in titles)
    marker = [d for d in drawn_texts if d.text == "›"]
    assert marker and text_box(marker[0])[2] <= 12
    assert_text_rules(drawn_texts)


def test_list_without_icons_is_unchanged(drawn_texts):
    img = Image.new("RGB", (theme.W, theme.H), theme.BG)
    drawn_texts.clear()
    draw_list(img, [ListItem("ROW", "VAL", "detail") for _ in range(3)], 0)
    titles = [d for d in drawn_texts if d.text == "ROW"]
    assert titles and all(d.x == 12 for d in titles)
    assert all(d.fill == theme.FG for d in titles)
    assert [d.x for d in drawn_texts if d.text == "detail"] == [14]
    marker = [d for d in drawn_texts if d.text == "›"]
    assert text_box(marker[0])[2] <= 12
    for y in range(22, 82):
        for x in range(12, 24):
            assert img.getpixel((x, y))[:3] != ORANGE


def test_long_detail_with_icons_still_fits(drawn_texts):
    img = Image.new("RGB", (theme.W, theme.H), theme.BG)
    drawn_texts.clear()
    draw_list(img, [ListItem("ROW", "", "x" * 60, icon="eye")], 0)
    det = [d for d in drawn_texts if d.text.startswith("x")]
    assert len(det) == 1 and det[0].x == 30 and det[0].text.endswith("…")
    assert_text_rules(drawn_texts)
