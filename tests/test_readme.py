"""The README must match the screens: it says START WATCH (not the old CCTV name) and has no emojis."""
import re
from pathlib import Path

README = (Path(__file__).resolve().parent.parent / "README.md").read_text(encoding="utf-8")


def test_readme_says_watch_not_cctv():
    assert "CCTV" not in README


def test_readme_has_no_emojis():
    assert all(ord(c) < 0x1F000 for c in README)


def test_readme_has_no_stale_screen_words():
    for stale in ("PEOPLE ONLY", "RECORD ON", "RECORD ONLY", "SENS "):
        assert stale not in README, stale
    assert not re.search(r"\bSENS\b", README)


def test_readme_names_the_menu_and_setup_rows_as_on_screen():
    from sentryzero.ui.screens import menu
    for title, _detail in menu.ITEMS:
        assert f"**{title}**" in README, title
    assert "WATCH MODE" in README
