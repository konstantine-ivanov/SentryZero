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


def test_store_install_comes_first():
    store = README.index("## Install from the Store")
    source = README.index("## Install from source (developers)")
    assert store < source
    assert "## Install on the CardputerZero" not in README


def test_source_install_clones_the_real_repo():
    assert "OWNER" not in README
    assert "git clone https://github.com/konstantine-ivanov/SentryZero ~/sentryzero" in README


def test_model_folder_is_only_for_a_downloaded_model():
    line = next(ln for ln in README.splitlines() if ln.startswith("- `~/.cache/sentryzero`"))
    assert "only" in line and "download" in line


def test_notices_name_the_bundled_opencv():
    notices = (Path(__file__).resolve().parent.parent / "THIRD_PARTY_NOTICES.md").read_text(
        encoding="utf-8")
    assert "opencv-python-headless" in notices and "Apache" in notices
    assert "/usr/share/doc/sentryzero/opencv-python-headless/" in notices


def test_readme_shows_the_store_screenshots():
    """The README shows every Store screenshot listed in app-builder.json, and each file exists."""
    import json
    root = Path(__file__).resolve().parent.parent
    readme = (root / "README.md").read_text(encoding="utf-8")
    shots = json.loads((root / "app-builder.json").read_text(encoding="utf-8"))["store"]["screenshots"]
    assert shots
    for rel in shots:
        assert f"]({rel})" in readme, rel
        assert (root / rel).is_file(), rel
