from sentryzero.stay_text import (MUTED_CAPTION, left_caption, minutes_between, stay_stop_line, stay_summary,
                                still_in_view_caption, stopped_caption)


def test_stay_texts():
    assert still_in_view_caption(12) == "🚶 Person still in view · 12 min"
    assert left_caption("14:19", 14) == "🚶 Person left 14:19 · 14 min"
    assert stay_summary("14:05", "14:19", 14, ["14:05", "14:06", "14:07"]) == (
        "🚶 Person left · 14:05–14:19 (14 min)\nRecorded: 14:05 14:06 14:07\n/get 14:05 sends one")
    many = [f"09:{i:02d}" for i in range(21)]
    assert stay_summary("09:00", "09:21", 21, many).splitlines()[1] == "Recorded: 09:00–09:20, one file per minute"
    assert stay_stop_line("14:05", 14) == "A person was in view from 14:05 (14 min, on the device)."
    assert minutes_between(100.0, 50.0) == 0


def test_twenty_pieces_are_still_listed_one_by_one():
    twenty = [f"09:{i:02d}" for i in range(20)]
    assert stay_summary("09:00", "09:20", 20, twenty).splitlines()[1] == "Recorded: " + " ".join(twenty)


def test_minutes_between_rounds_to_whole_minutes():
    assert minutes_between(0.0, 89.0) == 1
    assert minutes_between(0.0, 91.0) == 2
    assert minutes_between(1000.0, 1000.0 + 14 * 60) == 14


def test_muted_caption():
    assert MUTED_CAPTION == "🔕 Muted · updates paused"


def test_a_stay_cut_by_a_stop_says_stopped_not_left():
    # CCTV stopped (OFF, /disarm, closing the app, a camera error) while the person was still in view
    assert stopped_caption("14:19", 14) == "📴 Stopped 14:19 · person in view 14 min"
    assert stay_summary("14:05", "14:19", 14, ["14:05", "14:06"], cut=True) == (
        "🚶 Person in view · 14:05–14:19 (14 min), until watching stopped\nRecorded: 14:05 14:06\n/get 14:05 sends one")
    assert stay_summary("14:05", "14:19", 14, ["14:05"], cut=False).startswith("🚶 Person left · 14:05–14:19 (14 min)\n")
