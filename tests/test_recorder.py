import shutil
from datetime import datetime

import cv2
import numpy as np
import pytest
from helpers import FakeEncoder, FakeOut

from sentryzero.preroll import PreRollOutput
from sentryzero.recorder import ClipRecorder, HardwareClipRecorder, free_clip_path


def FIXED():
    return datetime(2026, 11, 19, 14, 32, 5)


_rng = np.random.default_rng(0)


def frame(h=48, w=64):
    return _rng.integers(0, 256, size=(h, w, 3), dtype=np.uint8)


class FakeWriter:
    def __init__(self, sink):
        self.sink = sink

    def write(self, f):
        self.sink.append(f)

    def close(self):
        pass


def touching_writer(path, fps, size):
    path.touch()
    return FakeWriter([])


class RaisingWriter:
    def write(self, f):
        raise OSError("disk full")

    def close(self):
        pass


def test_pre_roll_is_capped_and_flushed(tmp_path):
    fw = []
    rec = ClipRecorder(tmp_path, fps=10, size=(64, 48), pre_roll_s=2,
                       writer_factory=lambda p, f, s: FakeWriter(fw), clock=FIXED)
    for _ in range(50):
        rec.push(frame())
    path = rec.start()
    for _ in range(7):
        rec.push(frame())
    assert rec.stop() == path == tmp_path / "20261119-143205.mp4"
    assert len(fw) == 20 + 7


def test_same_second_gets_suffix(tmp_path):
    rec = ClipRecorder(tmp_path, 10, (64, 48), 2, writer_factory=touching_writer, clock=FIXED)
    first = rec.start()
    rec.stop()
    assert rec.start() == tmp_path / "20261119-143205-1.mp4" != first


def test_writer_failure_is_contained(tmp_path):
    rec = ClipRecorder(tmp_path, 10, (64, 48), 2, writer_factory=lambda p, f, s: RaisingWriter(), clock=FIXED)
    rec.start()
    rec.push(frame())  # must not raise
    assert rec.stop() is None and not rec.recording


def test_stop_when_idle_returns_none(tmp_path):
    assert ClipRecorder(tmp_path, 10, (64, 48), 2, clock=FIXED).stop() is None


@pytest.mark.ffmpeg
@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not on PATH")
def test_real_mp4_decodes(tmp_path):
    rec = ClipRecorder(tmp_path, 15, (320, 240), 5, clock=FIXED)
    for _ in range(100):
        rec.push(frame(240, 320))
    rec.start()
    for _ in range(30):
        rec.push(frame(240, 320))
    cap = cv2.VideoCapture(str(rec.stop()))
    assert abs(cap.get(cv2.CAP_PROP_FRAME_COUNT) - 105) <= 1  # 75 pre-roll + 30


def test_start_never_raises_when_clips_dir_is_unusable(tmp_path):
    blocker = tmp_path / "clips"
    blocker.write_text("not a folder")
    rec = ClipRecorder(blocker, 10, (64, 48), 2, writer_factory=touching_writer, clock=FIXED)
    rec.start()
    rec.push(frame())
    assert rec.stop() is None


def NOW():
    return datetime(2026, 11, 26, 10, 15, 0)


class FileOut(FakeOut):
    """A clip output that really writes bytes, like PyavOutput would."""

    def __init__(self, path):
        super().__init__()
        self.path = path

    def outputframe(self, frame, keyframe=True, timestamp=None, packet=None, audio=False):
        super().outputframe(frame, keyframe, timestamp)
        with open(self.path, "ab") as f:
            f.write(frame)


def hw(tmp_path, factory):
    pre = PreRollOutput(5)
    pre.start()
    enc = FakeEncoder(pre)
    enc.run(20)
    return HardwareClipRecorder(pre, tmp_path / "clips", factory, clock=NOW), enc


def test_free_clip_path_adds_a_number_when_taken(tmp_path):
    (tmp_path / "20261126-101500.mp4").touch()
    assert free_clip_path(tmp_path, NOW()).name == "20261126-101500-1.mp4"


def test_hardware_clip_has_pre_roll_and_live_video(tmp_path):
    outs = []
    rec, enc = hw(tmp_path, lambda p: outs.append(FileOut(p)) or outs[-1])
    path = rec.start()
    assert rec.recording and rec.current_path == path == tmp_path / "clips" / "20261126-101500.mp4"
    enc.run(2)
    assert rec.stop() == path and path.stat().st_size > 0
    assert outs[0].stopped and len(outs[0].frames) == 90 + 30
    assert not rec.recording


def test_hardware_recorder_survives_an_output_that_fails_to_open(tmp_path):
    def broken(path):
        raise OSError("disk gone")

    rec, enc = hw(tmp_path, broken)
    rec.start()
    enc.run(1)
    assert rec.stop() is None


def test_hardware_recorder_drops_an_empty_file(tmp_path):
    rec, enc = hw(tmp_path, lambda p: FakeOut())   # never writes the file
    rec.start()
    assert rec.stop() is None


# -- the clip in progress is reported until it is finished (/get leaves it alone) -----------------

class ClosingWriter(FakeWriter):
    """close() takes a while (ffmpeg rewrites the MP4 index): notes what the recorder reports meanwhile."""

    def __init__(self, rec_box, seen):
        super().__init__([])
        self.rec_box, self.seen = rec_box, seen

    def close(self):
        self.seen.append((self.rec_box[0].current_path, self.rec_box[0].recording))


def test_a_clip_is_reported_until_its_writer_has_closed(tmp_path):
    seen, box = [], []
    rec = ClipRecorder(tmp_path, 10, (64, 48), 2, writer_factory=lambda p, f, s: ClosingWriter(box, seen),
                       clock=FIXED)
    box.append(rec)
    path = rec.start()
    rec.push(frame())  # a live frame goes to the writer
    assert rec.stop() == path
    assert seen == [(path, True)]
    assert rec.current_path is None and not rec.recording


def test_a_failing_writer_close_still_ends_the_clip(tmp_path):
    class Broken(FakeWriter):
        def close(self):
            raise OSError("ffmpeg exited with code 1")

    rec = ClipRecorder(tmp_path, 10, (64, 48), 2, writer_factory=lambda p, f, s: Broken([]), clock=FIXED)
    rec.start()
    assert rec.stop() is None and rec.current_path is None and not rec.recording


def test_a_hardware_clip_is_reported_until_it_is_finalized(tmp_path):
    outs, seen = [], []
    rec, enc = hw(tmp_path, lambda p: outs.append(FileOut(p)) or outs[-1])
    path = rec.start()
    enc.run(1)
    close = rec.preroll.close_output

    def finalizing():  # the MP4 index is rewritten (faststart): about a second on the device
        seen.append((rec.current_path, rec.recording))
        close()

    rec.preroll.close_output = finalizing
    assert rec.stop() == path
    assert seen == [(path, True)]
    assert rec.current_path is None and not rec.recording


def test_a_hardware_clip_that_fails_to_finalize_still_ends(tmp_path):
    rec, enc = hw(tmp_path, lambda p: FileOut(p))
    rec.start()
    enc.run(1)

    def broken():
        raise OSError("disk gone")

    rec.preroll.close_output = broken
    assert rec.stop() is None and rec.current_path is None and not rec.recording
