import ast
from pathlib import Path

from sentryzero.power import PowerReading
from sentryzero.ui import theme
from sentryzero.ui.help_text import TOPICS
from sentryzero.ui.screens.cctv import PROBLEM_TITLES
from sentryzero.ui.status import TopStatus
from sentryzero.ui.widgets import draw_top_bar
from text_rules import AUDITED, Drawn, assert_text_rules, screen_classes, small_texts

UI_DIR = Path(__file__).resolve().parents[1] / "src" / "sentryzero" / "ui"


def test_every_screen_has_a_text_rule_test():
    names = {c.__name__ for c in screen_classes()}
    assert names == AUDITED
    assert names == {"MenuScreen", "SetupScreen", "DeleteAllScreen", "TelegramScreen", "TokenEntryScreen",
                     "PairingScreen", "CctvScreen", "TelegramProblemScreen", "TestCameraScreen",
                     "RecordedScreen", "PlayerScreen", "HelpScreen", "HelpPageScreen"}


def small_literal_sizes(source: str) -> list[tuple[int, str, int]]:
    """(line, function, size) for each font(...) / draw_text_center(...) call whose size is a literal under 12."""
    found = []
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.Call):
            continue
        name = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
        if name == "font":
            index = 0
        elif name == "draw_text_center":
            index = 3
        else:
            continue
        arg = node.args[index] if len(node.args) > index else None
        for kw in node.keywords:
            if kw.arg == "size":
                arg = kw.value
        if isinstance(arg, ast.Constant) and isinstance(arg.value, int) and arg.value < theme.MIN_TEXT_PX:
            found.append((node.lineno, name, arg.value))
    return found


def test_no_literal_font_size_under_12_in_the_ui_code():
    for path in UI_DIR.rglob("*.py"):
        assert small_literal_sizes(path.read_text(encoding="utf-8")) == [], path.name


def test_the_size_check_reads_the_size_not_y():
    source = chr(10).join([
        'draw_text_center(img, "X", 70, 9, c)',
        'draw_text_center(img, "X", y, size=10)',
        'x = font(9)',
        'draw_text_center(',
        '    img, "X", 5, 12)',
    ])
    assert small_literal_sizes(source) == [(1, "draw_text_center", 9), (2, "draw_text_center", 10), (3, "font", 9)]


def test_every_title_fits_the_top_bar(drawn_texts):
    titles = ["SENTRYZERO", "SETUP", "STORAGE", "TELEGRAM", "BOT TOKEN", "PAIR A PHONE", "START WATCH",
              *PROBLEM_TITLES.values(), "TEST CAMERA", "RECORDED 1234", "20261128-140512-1", "HELP",
              *(t.title for t in TOPICS)]
    status = TopStatus(True, PowerReading(100, "Full"), "23:59", cpu_pct=100)
    for title in titles:
        drawn_texts.clear()
        draw_top_bar(theme.new_frame(), title, status)
        assert drawn_texts
        assert_text_rules(drawn_texts)


def test_the_guard_catches_small_text():
    tiny, unknown, fine = Drawn("A", 11, 0, 0, "la"), Drawn("B", None, 0, 0, "la"), Drawn("C", 12, 0, 0, "la")
    assert small_texts([tiny, unknown, fine]) == [tiny, unknown]
