from collections import namedtuple

from sentryzero.settings import RecordingSettings
from sentryzero.storage import StorageUse, bytes_per_min, clips_bytes, existing_parent, make_room, measure, piece_bytes

Usage = namedtuple("Usage", "total used free")


def make_clips(d, names, size=100):
    paths = []
    for n in names:
        p = d / n
        p.write_bytes(b"x" * size)
        paths.append(p)
    return paths


NAMES = ["20261101-120000.mp4", "20261102-120000.mp4", "20261103-120000.mp4"]


def test_foreign_files_are_never_counted_or_deleted(tmp_path):
    make_clips(tmp_path, NAMES)
    for name in ("notes.txt", "holiday.mp4", "x.sent"):
        (tmp_path / name).write_bytes(b"y" * 500)
    assert clips_bytes(tmp_path) == 300
    use = measure(tmp_path, 300, 0, disk_usage=lambda p: Usage(0, 0, 10**9))
    make_room(tmp_path, 300, use)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["holiday.mp4", "notes.txt", "x.sent"]


def test_room_is_the_limit_or_what_the_card_allows(tmp_path):
    make_clips(tmp_path, NAMES)                       # 300 bytes used
    assert measure(tmp_path, 1000, 500, disk_usage=lambda p: Usage(0, 0, 10_000)) == StorageUse(300, 1000, 1000, 10_000)
    card = measure(tmp_path, 1000, 500, disk_usage=lambda p: Usage(0, 0, 900))
    assert (card.room, card.card_limited, card.pct) == (700, True, 42)
    assert measure(tmp_path, 1000, 500, disk_usage=lambda p: Usage(0, 0, 100)).pct == 100


def test_missing_folder_is_zero_bytes_and_measures_on_the_existing_parent(tmp_path):
    missing = tmp_path / "a" / "b"
    assert clips_bytes(missing) == 0
    assert existing_parent(missing) == tmp_path
    seen = []
    measure(missing, 10, 0, disk_usage=lambda p: seen.append(p) or Usage(0, 0, 5))
    assert seen == [tmp_path]


def test_make_room_deletes_oldest_until_the_next_piece_fits(tmp_path):
    a, b, c = make_clips(tmp_path, NAMES)
    assert make_room(tmp_path, 60, StorageUse(300, 250, 250, 10**9)) == [a, b] and c.exists()


def test_make_room_never_deletes_protected_and_removes_sidecars(tmp_path):
    a, b, c = make_clips(tmp_path, NAMES)
    for suffix in (".jpg", ".sent"):
        b.with_suffix(suffix).write_bytes(b"s")
    assert make_room(tmp_path, 250, StorageUse(302, 300, 300, 10**9), protect=[a]) == [b, c]
    assert a.exists() and not b.with_suffix(".jpg").exists() and not b.with_suffix(".sent").exists()


def test_piece_and_minute_bytes():
    rec = RecordingSettings()
    assert (bytes_per_min(rec), piece_bytes(rec)) == (15_000_000, 20_312_500)


def test_names_that_only_start_like_a_clip_are_never_counted_or_deleted(tmp_path):
    # e.g. a copy the user made: "20261101-120000 copy.mp4", "20261101-120000.backup.mp4"
    lookalikes = make_clips(tmp_path, ["20261101-120000 copy.mp4", "20261101-120000.backup.mp4",
                                       "20261101-120000 copy.jpg"], size=500)
    numbered, = make_clips(tmp_path, ["20261101-120000-2.mp4"])
    assert clips_bytes(tmp_path) == 100
    use = measure(tmp_path, 100, 0, disk_usage=lambda p: Usage(0, 0, 10**9))
    assert make_room(tmp_path, 100, use) == [numbered]
    assert all(p.exists() for p in lookalikes) and not numbered.exists()
