import pytest
from helpers import FakeEncoder, FakeOut

from sentryzero.preroll import PreRollOutput


def started(pre_roll_s=5, seconds=20, fps=15, gop=15):
    pre = PreRollOutput(pre_roll_s)
    pre.start()
    enc = FakeEncoder(pre, fps=fps, gop=gop)
    enc.run(seconds)
    return pre, enc


def test_clip_starts_at_the_newest_keyframe_at_least_pre_roll_old():
    pre, enc = started()            # frames 0..299, last one at 19.93 s
    out = FakeOut()
    pre.open_output(out)
    assert out.started
    assert out.frames[0] == (b"210", True, 0)     # keyframe at 14.0 s, the newest one <= 19.93 - 5
    assert len(out.frames) == 90                  # written at once, not 5 s later


def test_live_frames_follow_straight_away_with_rising_timestamps():
    pre, enc = started()
    out = FakeOut()
    pre.open_output(out)
    enc.run(1)
    assert out.frames[-1][0] == b"314"
    stamps = [ts for _, _, ts in out.frames]
    assert stamps == sorted(stamps) and len(set(stamps)) == len(stamps)


def test_close_finishes_the_file_and_stops_writing():
    pre, enc = started()
    out = FakeOut()
    pre.open_output(out)
    pre.close_output()
    written = len(out.frames)
    enc.run(1)
    assert out.stopped and len(out.frames) == written and not pre.is_open


def test_encoder_streams_are_given_to_every_clip_output():
    pre = PreRollOutput(5)
    pre._add_stream("video", "h264", width=1280, height=720)
    out = FakeOut()
    pre.open_output(out)
    assert out.streams == [("video", "h264", {"width": 1280, "height": 720})]


def test_split_clip_loses_nothing_and_overlaps_under_a_second():
    pre, enc = started()
    first, second = FakeOut(), FakeOut()
    pre.open_output(first)
    enc.run(10.4)                                  # first clip ends on frame 455 (not a keyframe)
    pre.close_output()
    pre.open_output(second)
    enc.run(1)
    last_of_first = int(first.frames[-1][0])
    first_of_second = int(second.frames[0][0])
    assert second.frames[0][1] is True and second.frames[0][2] == 0
    assert first_of_second <= last_of_first + 1    # nothing lost
    assert last_of_first - first_of_second < 15    # overlap under 1 s at 15 fps
    assert (last_of_first, first_of_second) == (455, 450)


def test_dark_scene_keeps_real_frame_timing():
    pre, enc = started(seconds=20, fps=5, gop=5)
    out = FakeOut()
    pre.open_output(out)
    gaps = {b[2] - a[2] for a, b in zip(out.frames, out.frames[1:])}
    assert gaps <= {200000, 200001, 199999}


def test_clip_opened_before_any_keyframe_waits_for_one():
    pre = PreRollOutput(5)
    pre.start()
    out = FakeOut()
    pre.open_output(out)
    enc = FakeEncoder(pre)
    enc.n = 1                                      # joins mid-GOP
    enc.run(2)
    assert out.frames[0] == (b"15", True, 0)


def test_second_open_without_close_is_refused():
    pre, _ = started()
    pre.open_output(FakeOut())
    with pytest.raises(RuntimeError):
        pre.open_output(FakeOut())


def test_stop_closes_an_open_clip():
    pre, _ = started()
    out = FakeOut()
    pre.open_output(out)
    pre.stop()
    assert out.stopped and pre.recording is False


def test_buffer_stays_bounded():
    pre, _ = started(seconds=600)
    assert len(pre) <= 6 * 15 + 1                  # pre-roll plus one GOP
