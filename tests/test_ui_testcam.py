import errno
import threading

import numpy as np
from ui_fakes import fake_ctx

from sentryzero.person import Detection
from sentryzero.picamera import CameraError
from sentryzero.ui import keys
from sentryzero.ui.keys import KeyEvent
from sentryzero.ui.screen import POP
from sentryzero.ui.widgets import SoftKey
from sentryzero.ui import theme
from sentryzero.ui_settings import UiSettings
from sentryzero.ui.screens.testcam import TestCameraScreen


class Cam:
    def __init__(self, flip):
        self.flip, self.closed, self.n = flip, False, 0

    def read(self):
        self.n += 1
        f = np.full((360, 640, 3), 90, np.uint8)
        if self.n > 12:
            f[100:250, 250:350] = 255         # something walks in
        return f

    def close(self):
        self.closed = True


class Det:
    def detect(self, frame):
        return [Detection(250, 100, 350, 250, 0.87)]


def ctx_with(tmp_path, cams, **kw):
    return fake_ctx(tmp_path, camera_factory=lambda flip: cams.append(Cam(flip)) or cams[-1],
                    detector_factory=Det, threaded=False, **kw)


def test_live_view_detects_and_releases_on_leave(tmp_path):
    cams = []
    s = TestCameraScreen()
    s.enter(ctx_with(tmp_path, cams))
    for i in range(30):
        s.tick(i * 0.2)
    assert s.last_person_pct == 87 and s.render(None).size == (320, 170)
    s.leave()
    assert cams[0].closed and s.detector is None


def test_busy_camera_shows_a_note_instead_of_closing_the_screen(tmp_path):
    def busy(flip):
        raise CameraError("busy", busy=True)

    s = TestCameraScreen()
    s.enter(fake_ctx(tmp_path, camera_factory=busy, detector_factory=Det, threaded=False))
    s.tick(0.0)
    assert s.error == "CAMERA BUSY" and s.detector is None   # the model isn't loaded for nothing
    assert s.render(None).size == (320, 170)
    assert s.on_key(KeyEvent(keys.ESC)) == POP


def test_loading_shows_the_moving_sign_then_the_picture(tmp_path):
    go, cams = threading.Event(), []

    def slow_camera(flip):
        go.wait(2)
        cams.append(Cam(flip))
        return cams[-1]

    ctx = fake_ctx(tmp_path, camera_factory=slow_camera, detector_factory=Det, threaded=True)
    ctx.ui_store.save(UiSettings(preview_fps=10))
    s = TestCameraScreen()
    s.enter(ctx)                                   # returns at once
    assert s.loading and s.tick_interval_s == 0.2 and s.render(None).size == (320, 170)
    go.set()
    for i in range(100):
        s.tick(i * 0.05)
        if not s.loading:
            break
        threading.Event().wait(0.02)
    assert not s.loading and s.camera is cams[0] and s.tick_interval_s == 0.1
    s.leave()


def test_leaving_while_loading_releases_what_the_load_opened(tmp_path):
    go, cams = threading.Event(), []

    def slow_camera(flip):
        go.wait(2)
        cams.append(Cam(flip))
        return cams[-1]

    s = TestCameraScreen()
    s.enter(fake_ctx(tmp_path, camera_factory=slow_camera, detector_factory=Det, threaded=True))
    assert s.on_key(KeyEvent(keys.ESC)) == POP
    s.leave()
    go.set()
    for _ in range(100):
        if cams and cams[0].closed:
            break
        threading.Event().wait(0.02)
    assert cams[0].closed


def test_memory_full_camera_says_restart(tmp_path):
    def full(flip):
        try:
            raise OSError(errno.ENOMEM, "Cannot allocate memory")
        except OSError as inner:
            raise CameraError("The camera opened but couldn't start.") from inner

    s = TestCameraScreen()
    s.enter(fake_ctx(tmp_path, camera_factory=full, detector_factory=Det, threaded=False))
    assert (s.error, s.error_hint) == ("CAMERA MEMORY FULL", "RESTART THE DEVICE") and s.detector is None


def labels(s):
    return s.soft_labels()          # the five strings render() passes to draw_soft_keys


def test_tuning_buttons_save_and_apply_at_once(tmp_path):
    cams = []
    ctx = ctx_with(tmp_path, cams)
    s = TestCameraScreen()
    s.enter(ctx)
    assert labels(s) == [SoftKey("PRS", "ON"), SoftKey("CHK", "50"), SoftKey("FPS", "5", value_first=True),
                         SoftKey("SNS", "MED"), "BACK"]
    s.on_key(KeyEvent(keys.SOFT2))
    s.on_key(KeyEvent(keys.SOFT3))
    s.on_key(KeyEvent(keys.SOFT4))
    ui = ctx.ui_store.load()
    assert (ui.person_pct, ui.preview_fps, ui.sensitivity) == (70, 10, "HIGH")
    assert labels(s) == [SoftKey("PRS", "ON"), SoftKey("CHK", "70"), SoftKey("FPS", "10", value_first=True),
                         SoftKey("SNS", "HIGH"), "BACK"]
    assert s.detector.confidence == 0.7 and s.tick_interval_s == 0.1 and s.motion.threshold == 18
    assert len(cams) == 1 and not cams[0].closed                  # no camera reopen


def test_person_off_unloads_the_model_and_on_loads_it_again(tmp_path):
    cams = []
    s = TestCameraScreen()
    s.enter(ctx_with(tmp_path, cams))
    s.on_key(KeyEvent(keys.SOFT1))
    assert not s.person_on and s.detector is None and s.worker is None
    assert labels(s)[0] == SoftKey("PRS", "OFF")
    s.on_key(KeyEvent(keys.SOFT2))                                   # CHK is off while PERSON OFF
    assert s.ctx.ui_store.load().person_pct == 50
    s.on_key(KeyEvent(keys.SOFT1))
    s.tick(0.0)
    assert s.person_on and s.detector is not None


def test_person_toggle_while_loading_keeps_one_model(tmp_path):
    go = threading.Event()
    go.set()

    class SlowDet(Det):
        def __init__(self):
            go.wait(2)

    cams = []
    ctx = fake_ctx(tmp_path, camera_factory=lambda flip: cams.append(Cam(flip)) or cams[-1],
                   detector_factory=SlowDet, threaded=True)
    s = TestCameraScreen()
    s.enter(ctx)
    for i in range(100):
        s.tick(i * 0.05)
        if not s.loading:
            break
        threading.Event().wait(0.02)
    go.clear()
    s.on_key(KeyEvent(keys.SOFT1))      # OFF
    s.on_key(KeyEvent(keys.SOFT1))      # ON: loading a model
    s.on_key(KeyEvent(keys.SOFT1))      # OFF again before it arrives
    go.set()
    threading.Event().wait(0.3)
    s.tick(10.0)
    assert not s.person_on and s.detector is None and s.worker is None
    s.leave()
    for _ in range(100):                # the model that arrived late was closed, not leaked
        if not [t for t in threading.enumerate() if t.name == "person-worker"]:
            break
        threading.Event().wait(0.02)
    assert not [t for t in threading.enumerate() if t.name == "person-worker"]


def test_keys_wait_while_loading(tmp_path):
    go = threading.Event()
    s = TestCameraScreen()
    s.enter(fake_ctx(tmp_path, camera_factory=lambda flip: go.wait(2) and Cam(flip),
                     detector_factory=Det, threaded=True))
    s.on_key(KeyEvent(keys.SOFT3))
    assert s.ctx.ui_store.load().preview_fps == 5
    go.set()
    s.leave()


def test_back_while_the_camera_opens_skips_the_model_and_frees_the_camera(tmp_path):
    opened, go, cams, models = threading.Event(), threading.Event(), [], []

    def camera(flip):
        cams.append(Cam(flip))
        opened.set()
        go.wait(2)
        return cams[-1]

    def detector():
        models.append(1)
        return Det()

    s = TestCameraScreen()
    s.enter(fake_ctx(tmp_path, camera_factory=camera, detector_factory=detector, threaded=True))
    assert opened.wait(2)
    s.leave()                                      # BACK while the camera is still opening
    go.set()
    for _ in range(100):
        if cams[0].closed:
            break
        threading.Event().wait(0.02)
    assert cams[0].closed and models == []         # freed at once: no model loaded for nothing


def test_check_pressed_while_the_model_reloads_applies_to_it(tmp_path):
    go = threading.Event()
    go.set()

    class SlowDet(Det):
        def __init__(self):
            go.wait(2)
            self.confidence = 0.5                  # what the factory read when the load started

    cams = []
    ctx = fake_ctx(tmp_path, camera_factory=lambda flip: cams.append(Cam(flip)) or cams[-1],
                   detector_factory=SlowDet, threaded=True)
    s = TestCameraScreen()
    s.enter(ctx)
    for i in range(100):
        s.tick(i * 0.05)
        if not s.loading:
            break
        threading.Event().wait(0.02)
    go.clear()
    s.on_key(KeyEvent(keys.SOFT1))                 # OFF
    s.on_key(KeyEvent(keys.SOFT1))                 # ON: "PERSON ..." while the model loads
    s.on_key(KeyEvent(keys.SOFT2))                 # CHK 70% meanwhile
    go.set()
    for i in range(100):
        s.tick(10 + i * 0.05)
        if s.detector is not None:
            break
        threading.Event().wait(0.02)
    assert s.detector.confidence == 0.7
    s.leave()


def test_quick_person_presses_load_the_model_once(tmp_path):
    go, made = threading.Event(), []
    go.set()

    class SlowDet(Det):
        def __init__(self):
            made.append(self)
            go.wait(2)

    cams = []
    s = TestCameraScreen()
    s.enter(fake_ctx(tmp_path, camera_factory=lambda flip: cams.append(Cam(flip)) or cams[-1],
                     detector_factory=SlowDet, threaded=True))
    for i in range(100):
        s.tick(i * 0.05)
        if not s.loading:
            break
        threading.Event().wait(0.02)
    go.clear()
    for _ in range(6):                             # OFF, ON, OFF, ON, OFF, ON while the reload is slow
        s.on_key(KeyEvent(keys.SOFT1))
    go.set()
    for i in range(100):
        s.tick(10 + i * 0.05)
        if s.detector is not None:
            break
        threading.Event().wait(0.02)
    assert s.person_on and s.detector is not None and len(made) == 2   # the first load + one reload
    s.leave()


def test_person_keys_do_nothing_when_the_camera_failed(tmp_path):
    def busy(flip):
        raise CameraError("busy", busy=True)

    s = TestCameraScreen()
    s.enter(fake_ctx(tmp_path, camera_factory=busy, detector_factory=Det, threaded=False))
    s.on_key(KeyEvent(keys.SOFT1))
    s.on_key(KeyEvent(keys.SOFT1))
    s.on_key(KeyEvent(keys.SOFT2))
    assert s.detector is None and s.worker is None and s.ctx.ui_store.load().person_pct == 50


def test_drawing_does_not_read_the_settings_file(tmp_path):
    cams = []
    ctx = ctx_with(tmp_path, cams)
    s = TestCameraScreen()
    s.enter(ctx)
    reads = []
    load = ctx.ui_store.load
    ctx.ui_store.load = lambda: reads.append(1) or load()
    for i in range(5):
        s.tick(i * 0.2)
        s.render(None)
    assert reads == []
    s.on_key(KeyEvent(keys.SOFT3))                 # a change still saves and shows
    assert s.soft_labels()[2] == SoftKey("FPS", "10", value_first=True) and load().preview_fps == 10


def test_person_label_says_still_or_moving(tmp_path):
    s = TestCameraScreen()
    s.enter(ctx_with(tmp_path, []))
    box = Detection(250, 100, 350, 250, 0.87)
    s._take_result([box], 0.0)
    s._take_result([box], 0.5)
    assert s._person_label(box) == "PERSON 87% · STILL"
    low = Detection(250, 200, 350, 350, 0.87)
    s._take_result([low], 1.0)
    assert s._person_label(low).endswith("· MOVING")
    s._take_result([], 1.5)                      # an empty result changes nothing
    assert s.moving


def test_soft_keys_use_short_words(tmp_path):
    s = TestCameraScreen()
    s.enter(ctx_with(tmp_path, []))
    assert labels(s) == [SoftKey("PRS", "ON"), SoftKey("CHK", "50"), SoftKey("FPS", "5", value_first=True),
                         SoftKey("SNS", "MED"), "BACK"]
    s.on_key(KeyEvent(keys.SOFT1))
    assert labels(s)[0] == SoftKey("PRS", "OFF")


class BigCam:
    def __init__(self, flip=False):
        pass

    def read(self):
        return np.full((720, 1280, 3), (0, 0, 255), np.uint8)       # one colour (BGR red)

    def close(self):
        pass


def live(tmp_path, detections=()):
    s = TestCameraScreen()
    s.enter(fake_ctx(tmp_path, camera_factory=BigCam, detector_factory=Det, threaded=False))
    s.tick(0.0)
    s.detections = list(detections)
    return s


def test_picture_is_whole_with_side_bars(tmp_path):
    img = live(tmp_path).render(None)
    assert img.getpixel((25, 80)) == theme.BG and img.getpixel((295, 80)) == theme.BG
    assert img.getpixel((160, 21)) == (255, 0, 0) and img.getpixel((160, 142)) == (255, 0, 0)


def test_person_box_is_scaled_into_the_picture(tmp_path):
    s = live(tmp_path, [Detection(640, 0, 1280, 720, 0.9)])
    img = s.render(None)
    # the label sits at the top-right; look at the bottom half of the outline
    y = 120
    xs = [x for x in range(320) if img.getpixel((x, y)) == theme.FG]
    assert abs(min(xs) - 160) <= 1 and abs(max(xs) - 269) <= 1
    # scan only the picture: the soft-key row below SOFT_TOP has white text too
    ys = [yy for yy in range(theme.TOP_H, theme.SOFT_TOP) if img.getpixel((200, yy)) == theme.FG]
    assert abs(max(ys) - 143) <= 1


def test_person_label_stays_on_screen_at_the_edges(tmp_path, drawn_texts):
    from text_rules import assert_text_rules, text_box
    for box in (Detection(1000, 0, 1280, 300, 0.87), Detection(300, 400, 600, 720, 0.87),
                Detection(1000, 400, 1280, 720, 0.87)):
        s = live(tmp_path, [box])
        drawn_texts.clear()
        s.render(None)
        assert_text_rules(drawn_texts)
        label = next(d for d in drawn_texts if d.text.startswith("PERSON 87%"))
        left, top, right, bottom = text_box(label)
        assert 0 <= left and right <= theme.W and top >= theme.TOP_H and bottom <= theme.SOFT_TOP


def test_test_camera_follows_text_rules(tmp_path, drawn_texts):
    from text_rules import assert_text_rules

    def check(s):
        drawn_texts.clear()
        s.render(None)
        assert_text_rules(drawn_texts)

    def busy(flip):
        raise CameraError("busy", busy=True)

    def full(flip):
        try:
            raise OSError(errno.ENOMEM, "Cannot allocate memory")
        except OSError as inner:
            raise CameraError("The camera opened but couldn't start.") from inner

    for factory in (busy, full):
        s = TestCameraScreen()
        s.enter(fake_ctx(tmp_path, camera_factory=factory, detector_factory=Det, threaded=False))
        s.tick(0.0)
        check(s)
    go = threading.Event()
    s = TestCameraScreen()
    s.enter(fake_ctx(tmp_path, camera_factory=lambda f: go.wait(2) or BigCam(), detector_factory=Det, threaded=True))
    check(s)                                                   # loading
    go.set()
    s.leave()
    s = live(tmp_path)
    check(s)
    s.detections = [Detection(500, 200, 800, 600, 0.87)]
    check(s)
    s.on_key(KeyEvent(keys.SOFT1))                             # PRS OFF
    check(s)
    s.on_key(KeyEvent(keys.SOFT1))                             # PRS loading
    check(s)
    s.ctx.ui_store.save(UiSettings(person_pct=70, preview_fps=15))
    for sens in ("LOW", "MEDIUM", "HIGH"):
        s._ui = s.ctx.ui_store.load()
        s._ui.sensitivity = sens
        check(s)


def _label_boxes(drawn_texts):
    from text_rules import text_box
    boxes = []
    for d in drawn_texts:
        if d.text.startswith("PERSON ") and "%" in d.text and "·" in d.text and d.text.endswith(("STILL", "MOVING")):
            left, top, right, bottom = text_box(d)
            boxes.append((d.text, left - 3, top, right + 2, bottom + 3))      # the black-on-white background box
    return boxes


def _overlap(a, b):
    return a[1] <= b[3] and b[1] <= a[3] and a[2] <= b[4] and b[2] <= a[4]


def test_labels_of_people_close_together_never_overlap(tmp_path, drawn_texts):
    from text_rules import assert_text_rules
    s = live(tmp_path, [Detection(300, 200, 420, 700, 0.71), Detection(420, 210, 540, 700, 0.93),
                        Detection(560, 205, 700, 700, 0.55)])
    drawn_texts.clear()
    s.render(None)
    assert_text_rules(drawn_texts)
    boxes = _label_boxes(drawn_texts)
    assert len(boxes) == 3
    for i, a in enumerate(boxes):
        for b in boxes[i + 1:]:
            assert not _overlap(a, b), (a, b)
    assert any(t.startswith("PERSON 93%") for t, *_ in boxes)


def test_a_crowd_drops_labels_rather_than_overlapping(tmp_path, drawn_texts):
    dets = [Detection(300 + 15 * i, 200, 420 + 15 * i, 700, 0.5 + 0.05 * i) for i in range(8)]
    s = live(tmp_path, dets)
    drawn_texts.clear()
    img = s.render(None)
    boxes = _label_boxes(drawn_texts)
    assert 1 <= len(boxes) < 8
    for i, a in enumerate(boxes):
        for b in boxes[i + 1:]:
            assert not _overlap(a, b), (a, b)
    assert any(t.startswith("PERSON 85%") for t, *_ in boxes)           # the most sure one is drawn
    assert img.getpixel((102, 120)) == theme.FG                          # the first box's left edge, mid-height
