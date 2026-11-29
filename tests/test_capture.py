import cv2
import numpy as np
import pytest

from sentryzero.capture import OpenCVCapture


class FakeCap:
    def __init__(self, ok=True, backend="V4L2", opened=True, frames=None):
        self.ok = ok
        self.backend = backend
        self.opened = opened
        self.frames = list(frames or [])  # returned in order; the last one repeats
        self.reads = 0
        self.props = {}

    def isOpened(self):
        return self.opened

    def getBackendName(self):
        if not self.opened:  # real OpenCV raises when the camera didn't open
            raise cv2.error("no backend")
        return self.backend

    def set(self, prop, value):
        self.props[prop] = value
        return True

    def read(self):
        self.reads += 1
        if not self.ok:
            return False, None
        if self.frames:
            return True, (self.frames.pop(0) if len(self.frames) > 1 else self.frames[0])
        return True, np.zeros((480, 640, 3), np.uint8)

    def release(self):
        pass


def make(ok=True, sleeps=None):
    sleeps = [] if sleeps is None else sleeps
    return OpenCVCapture(0, 1280, 720, 15, open_fn=lambda device: FakeCap(ok),
                         sleep=sleeps.append, clock=lambda: 0.0)


def test_resizes_to_configured_size():
    assert make().read().shape == (720, 1280, 3)


def test_failed_read_returns_none():
    assert make(ok=False).read() is None


def test_paces_to_fps():
    sleeps = []
    cap = make(sleeps=sleeps)
    cap.read()
    cap.read()
    assert len(sleeps) == 1 and sleeps[0] == pytest.approx(1 / 15)


def open_with(fake):
    return OpenCVCapture(0, 1280, 720, 15, open_fn=lambda device: fake, sleep=lambda s: None, clock=lambda: 0.0)


def test_linux_webcams_are_asked_for_mjpg_before_the_size():
    # Measured on an A4tech FHD webcam: 7.7 fps uncompressed at 1280x720, 15 fps as MJPG.
    fake = FakeCap(backend="V4L2")
    open_with(fake)
    assert fake.props[cv2.CAP_PROP_FOURCC] == cv2.VideoWriter_fourcc(*"MJPG")
    assert next(iter(fake.props)) == cv2.CAP_PROP_FOURCC  # V4L2 picks the size per format


def test_other_backends_keep_their_default_format():
    fake = FakeCap(backend="MSMF")
    open_with(fake)
    assert cv2.CAP_PROP_FOURCC not in fake.props


def test_camera_that_failed_to_open_reads_none_instead_of_crashing():
    assert open_with(FakeCap(opened=False)).read() is None


def scene(seed):
    rng = np.random.default_rng(seed)
    return cv2.GaussianBlur(rng.integers(0, 256, (720, 1280, 3), dtype=np.uint8), (31, 31), 0)


def cut_short(frame, keep=0.5):
    """What OpenCV hands over when part of a webcam's MJPG frame was lost on USB: the decoder
    fills the missing bottom part with flat gray (seen on an A4tech webcam in a VMware VM)."""
    jpeg = cv2.imencode(".jpg", frame)[1].tobytes()
    return cv2.imdecode(np.frombuffer(jpeg[:int(len(jpeg) * keep)] + b"\xff\xd9", np.uint8), cv2.IMREAD_COLOR)


def test_cut_short_frame_is_replaced_by_the_next_good_one():
    good = scene(2)
    fake = FakeCap(frames=[cut_short(scene(1)), good])
    assert np.array_equal(open_with(fake).read(), good)


def test_lasting_damage_repeats_the_last_good_frame():
    good = scene(1)
    fake = FakeCap(frames=[good, cut_short(scene(2))])  # every read after the first is damaged
    cap = open_with(fake)
    cap.read()
    reads_before = fake.reads
    assert np.array_equal(cap.read(), good)
    assert fake.reads - reads_before == 3  # the damaged read plus two retries, then give up


def test_plain_mid_gray_scene_is_not_mistaken_for_damage():
    rng = np.random.default_rng(3)
    wall = np.clip(128 + rng.normal(0, 2, (720, 1280, 3)), 0, 255).astype(np.uint8)
    fake = FakeCap(frames=[wall])
    assert np.array_equal(open_with(fake).read(), wall)
    assert fake.reads == 1
