import cv2
import numpy as np
import pytest

from sentryzero.picamera import (CameraError, PiCameraSource, frame_duration_limits, frame_rate_scale,
                               lores_size)


class FakeRequest:
    def __init__(self, ts):
        self.ts = ts

    def get_metadata(self):
        return {"SensorTimestamp": self.ts}

    def release(self):
        pass


class FakePicamera2:
    def __init__(self, gap_ns=66_666_667, lores=None, fail_capture=False, main=None):
        self.gap, self.t, self.lores, self.fail_capture = gap_ns, 0, lores, fail_capture
        self.main, self.captured = main, []
        self.config, self.controls, self.started_with = None, [], None
        self.stopped = self.closed = self.started = False

    def start(self):
        self.started = True

    def stop(self):
        self.stopped = True

    def create_video_configuration(self, **kwargs):
        return kwargs

    def configure(self, config):
        self.config = config

    def start_recording(self, encoder, output):
        self.started_with = (encoder, output)

    def capture_request(self):
        self.t += self.gap
        return FakeRequest(self.t)

    def set_controls(self, controls):
        self.controls.append(controls)

    def capture_array(self, name):
        assert name in ("lores", "main")
        self.captured.append(name)
        if self.fail_capture:
            raise RuntimeError("camera timeout")
        return self.main if name == "main" else self.lores

    def stop_recording(self):
        self.stopped = True

    def close(self):
        self.closed = True


def make(fake, flip=False, calls=None, wrap=lambda preroll: preroll):
    calls = {} if calls is None else calls
    return PiCameraSource(1280, 720, 15, 5, flip, 5, 2000,
                          picamera_factory=lambda: fake,
                          encoder_factory=lambda bitrate, iperiod: calls.setdefault("encoder", (bitrate, iperiod)),
                          transform_factory=lambda rotate: ("rot180", rotate),
                          output_wrapper=wrap)


def test_lores_keeps_the_picture_shape():
    assert lores_size(1280, 720) == (640, 360)
    assert lores_size(1920, 1080) == (640, 360)
    assert lores_size(1280, 960) == (640, 480)
    assert lores_size(320, 240) == (320, 240)


@pytest.mark.parametrize("gap_ms, scale", [(80, 1.2), (66.667, 1.0), (69, 1.0), (400, 2.0)])
def test_frame_rate_scale_spots_a_slow_camera(gap_ms, scale):
    stamps = [round(i * gap_ms * 1e6) for i in range(16)]
    assert frame_rate_scale(stamps, 15) == pytest.approx(scale, abs=0.01)


def test_frame_duration_limits_correct_for_the_slow_clock():
    assert frame_duration_limits(15, 5, 1.2) == (55556, 166667)
    assert frame_duration_limits(15, 5, 1.0) == (66667, 200000)


def test_configures_full_view_upright_yuv_streams_and_hardware_encoder():
    fake, calls = FakePicamera2(), {}
    src = make(fake, calls=calls)
    cfg = fake.config
    assert cfg["main"] == {"size": (1280, 720), "format": "YUV420"}
    assert cfg["lores"] == {"size": (640, 360), "format": "YUV420"}
    assert cfg["sensor"] == {"output_size": (1640, 1232)}
    assert cfg["transform"] == ("rot180", True)              # the camera sits upside down in the case
    assert cfg["controls"] == {"FrameDurationLimits": (66667, 66667)}  # fixed while calibrating
    assert calls["encoder"] == (2_000_000, 15)               # one keyframe per second
    assert fake.started_with[1] is src.preroll


def test_encoder_gets_the_pre_roll_wrapped_as_a_picamera2_output():
    # picamera2's encoder only accepts subclasses of its own Output class (seen on the device).
    fake = FakePicamera2()
    src = make(fake, wrap=lambda preroll: ("wrapped", preroll))
    assert fake.started_with[1] == ("wrapped", src.preroll)


def test_flip_setting_cancels_the_built_in_correction():
    fake = FakePicamera2()
    make(fake, flip=True)
    assert fake.config["transform"] == ("rot180", False)


def test_slow_camera_clock_is_corrected_after_start():
    fake = FakePicamera2(gap_ns=80_000_000)                  # asked 15 fps, delivers 12.5
    src = make(fake)
    assert src.frame_rate_scale == pytest.approx(1.2, abs=0.01)
    assert fake.controls[-1] == {"FrameDurationLimits": (55556, 166667)}


def test_read_returns_the_low_res_stream_as_bgr():
    bgr = np.zeros((360, 640, 3), np.uint8)
    bgr[:, :320] = (200, 40, 40)
    bgr[:, 320:] = (40, 200, 40)
    fake = FakePicamera2(lores=cv2.cvtColor(bgr, cv2.COLOR_BGR2YUV_I420))
    out = make(fake).read()
    assert out.shape == (360, 640, 3)
    assert np.abs(out.astype(int) - bgr.astype(int)).mean() < 4


def test_read_sharp_returns_the_main_stream_as_bgr():
    bgr = np.zeros((720, 1280, 3), np.uint8)
    bgr[:, :640] = (200, 40, 40)
    bgr[:, 640:] = (40, 200, 40)
    fake = FakePicamera2(main=cv2.cvtColor(bgr, cv2.COLOR_BGR2YUV_I420))
    out = make(fake).read_sharp()
    assert fake.captured == ["main"]
    assert out.shape == (720, 1280, 3)
    assert np.abs(out.astype(int) - bgr.astype(int)).mean() < 4


def test_failed_sharp_capture_reads_none():
    assert make(FakePicamera2(fail_capture=True)).read_sharp() is None


def test_read_sharp_after_close_is_none():
    src = make(FakePicamera2())
    src.close()
    assert src.read_sharp() is None


def test_failed_capture_reads_none():
    assert make(FakePicamera2(fail_capture=True)).read() is None


def test_busy_camera_gives_a_clear_error():
    def busy():
        raise RuntimeError("Camera __init__ sequence did not complete")

    with pytest.raises(CameraError, match="busy or missing") as info:
        PiCameraSource(1280, 720, 15, 5, False, 5, 2000, picamera_factory=busy,
                       encoder_factory=lambda b, i: None, transform_factory=lambda r: None)
    assert info.value.busy is True


def test_failure_after_the_camera_opened_is_not_called_busy():
    # Seen on the device: a programming error ("Must pass Output") was reported as "camera busy".
    class BrokenConfigure(FakePicamera2):
        def configure(self, config):
            raise RuntimeError("Must pass Output")

    fake = BrokenConfigure()
    with pytest.raises(CameraError, match="opened but couldn't start") as info:
        make(fake)
    assert info.value.busy is False
    assert fake.closed


def test_close_stops_recording_and_frees_the_camera():
    fake = FakePicamera2()
    make(fake).close()
    assert fake.stopped and fake.closed


def test_preview_only_camera_starts_without_the_encoder():
    fake = FakePicamera2()
    src = PiCameraSource(1280, 720, 15, 5, False, 5, 2000, picamera_factory=lambda: fake,
                         encoder_factory=lambda b, i: pytest.fail("no encoder wanted"),
                         transform_factory=lambda r: None, output_wrapper=lambda p: p, encoder=False)
    assert fake.started_with is None and fake.started and src.preroll is None
    src.close()
    assert fake.stopped and fake.closed


def test_keep_open_stops_without_closing():
    fake = FakePicamera2()
    src = make(fake)
    src.keep_open = True
    src.close()
    assert fake.stopped and not fake.closed


def test_close_lets_go_of_the_camera_before_freeing_memory():
    import gc
    import weakref

    fake = FakePicamera2()
    ref = weakref.ref(fake)
    src = make(fake)
    del fake
    gc.disable()
    try:
        src.close()
        assert ref() is None              # nothing keeps the old camera (and its buffers) alive
        src.close()                       # closing twice is harmless
        assert src.read() is None
    finally:
        gc.enable()
