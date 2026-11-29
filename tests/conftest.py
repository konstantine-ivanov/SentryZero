import pytest

import text_rules


@pytest.fixture(autouse=True)
def _no_folder_move_in_the_real_home(monkeypatch):
    # cli.main moves the old folders in the real home; tests must never do that.
    monkeypatch.setattr("sentryzero.cli.move_old_folders", lambda home, config=None: [])


@pytest.fixture
def drawn_texts(monkeypatch):
    """Every text drawn on a 320x170 image during the test (see tests/text_rules.py)."""
    return text_rules.start_recording(monkeypatch)


@pytest.fixture(autouse=True)
def _screen_text_at_least_12px(monkeypatch):
    """Fail any test that draws text under 12 px on a 320x170 image."""
    drawn = text_rules.start_recording(monkeypatch)
    yield
    small = text_rules.small_texts(drawn)
    assert not small, "text under 12 px on the screen: " + ", ".join(f"{d.text!r} ({d.size})" for d in small)
