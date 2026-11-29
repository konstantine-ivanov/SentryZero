from datetime import datetime
from pathlib import Path

from sentryzero.clips import clip_started, delete_all, delete_clip, list_clips, mark_sent


def clip(d, name, person=False):
    p = d / f"{name}.mp4"
    p.write_bytes(b"x" * 100)
    if person:
        p.with_suffix(".jpg").write_bytes(b"j")
    return p


def test_list_newest_first_with_markers(tmp_path):
    a = clip(tmp_path, "20261126-141600", person=True)
    b = clip(tmp_path, "20261126-143300")
    mark_sent(a)
    (tmp_path / "junk.mp4").write_bytes(b"")
    infos = list_clips(tmp_path)
    assert [i.path for i in infos] == [b, a]
    assert (infos[1].person, infos[1].sent, infos[0].person, infos[0].sent) == (True, True, False, False)


def test_delete_removes_sidecars(tmp_path):
    a = clip(tmp_path, "20261126-141600", person=True)
    mark_sent(a)
    delete_clip(list_clips(tmp_path)[0])
    assert list(tmp_path.iterdir()) == []
    clip(tmp_path, "20261126-141601")
    clip(tmp_path, "20261126-141602")
    assert delete_all(tmp_path) == 2


def test_missing_folder_is_an_empty_list(tmp_path):
    assert list_clips(tmp_path / "none") == []


def test_only_exact_clip_names_are_clips(tmp_path):
    # A copy or backup whose name only starts like a clip is the user's file: never listed (nor counted
    # or deleted, see test_storage). A same-second clip's "-2" is part of a clip name.
    for name in ("20261101-120000 copy", "20261101-120000.backup", "20261101-1200001", "20261101-120000-"):
        clip(tmp_path, name)
    numbered = clip(tmp_path, "20261101-120000-2")
    assert [i.path for i in list_clips(tmp_path)] == [numbered]
    assert list_clips(tmp_path)[0].started == datetime(2026, 11, 1, 12, 0, 0)


def test_clip_started_reads_the_time_from_an_exact_name():
    assert clip_started(Path("20261126-141600.mp4")) == datetime(2026, 11, 26, 14, 16, 0)
    assert clip_started(Path("20261126-141600-12.mp4")) == datetime(2026, 11, 26, 14, 16, 0)
    for name in ("20261126-141600 copy.mp4", "20261126-141600.backup.mp4", "x20261126-141600.mp4",
                 "20261326-141600.mp4", "2026112-1416000.mp4"):
        assert clip_started(Path(name)) is None, name
