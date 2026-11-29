"""Test camera: the live picture with what detection sees (movement and people), for tuning.

Nothing is recorded. The whole picture is shown (bars at the sides if needed). Soft keys:
PRS ON/OFF (person check, this screen only), CHK % (person check level), FPS (preview speed),
SNS (motion sensitivity), BACK. CHK, FPS and SNS change the same saved values as Setup, so what
is tuned here is what START WATCH uses; they apply at once.

The camera and the person model load in the background when this screen opens (a moving bar shows
meanwhile) and are freed when it closes, also when it closes before they have finished loading.
Keep the top of this module light: OpenCV and the CCTV code load in the background job.
"""

from __future__ import annotations

import collections
import logging
import threading
from dataclasses import dataclass
from typing import Any

from PIL import Image, ImageDraw

from sentryzero.movement import moved
from sentryzero.ui import keys, theme
from sentryzero.ui.loading import LOADING_TICK_S, BackgroundJob, camera_error_text, draw_loading
from sentryzero.ui.screen import POP, STAY, Nav, Screen
from sentryzero.ui.widgets import SoftKey, draw_soft_keys, draw_text_center, draw_top_bar, fit_picture
from sentryzero.ui_settings import (PERSON_STEPS, PREVIEW_FPS_STEPS, apply_ui_settings, next_sensitivity,
                                  next_step)

log = logging.getLogger(__name__)

BOX_HOLD_S = 2.0   # person boxes go away when no newer person check has confirmed them
SENS_LABELS = {"LOW": "LOW", "MEDIUM": "MED", "HIGH": "HIGH"}


@dataclass
class _Loaded:
    """What the background load opened."""
    cv2: Any
    camera: Any
    motion_cls: type
    detector: Any = None
    worker: Any = None


def _close_quietly(close, what: str) -> None:
    try:
        close()
    except Exception:
        log.exception("Error while closing %s", what)


def _release_loaded(loaded: _Loaded) -> None:
    """Close what a load opened (the screen was left before the load finished)."""
    _close_quietly(loaded.camera.close, "the camera")
    if loaded.worker is not None:
        _close_quietly(loaded.worker.close, "the person check")


def _release_person(person: tuple) -> None:
    """Close a person check nobody wants any more (PERSON OFF pressed while it loaded)."""
    _close_quietly(person[1].close, "the person check")


class TestCameraScreen(Screen):
    help_topic = "testcam"
    __test__ = False        # not a pytest test class, despite the name
    title = "TEST CAMERA"
    tick_interval_s = LOADING_TICK_S   # PREVIEW SPEED once the camera is open

    def enter(self, ctx) -> None:
        super().enter(ctx)
        self.person_on = True           # this screen only: ON every time it opens
        self.error = ""                 # shown instead of the picture when the camera won't open
        self.error_hint = ""
        self.loading = False
        self.camera = self.detector = self.worker = None
        self.frame = None
        self.detections: list = []
        self.last_person_pct = 0
        self._prev_people: list = []     # the last non-empty detections
        self.moving = False
        self._now = 0.0                 # time of the last tick
        self._job: BackgroundJob | None = None          # the camera (and model) load
        self._person_job: BackgroundJob | None = None   # the model, after PERSON ON
        self._dropped_person_job: BackgroundJob | None = None   # cancelled by PERSON OFF, maybe still loading
        self._checked_at: float | None = None    # when the last person check was started
        self._detections_at: float | None = None
        self._reads: collections.deque[float] = collections.deque()   # frame times, for FPS
        self._start()

    # -- camera and person model ------------------------------------------------------------
    def _start(self) -> None:
        """Load the camera, then the person model, in the background, with the settings as they are now."""
        self._ui = self.ctx.ui_store.load()        # kept here: drawing never reads the file
        self.settings = apply_ui_settings(self.ctx.settings, self._ui)
        self.loading = True
        self.tick_interval_s = LOADING_TICK_S      # the moving bar
        cancel = self._cancel = threading.Event()
        self._job = BackgroundJob(lambda: self._load(cancel), threaded=self.ctx.threaded)
        self._poll_load()

    def _load(self, cancel: threading.Event) -> _Loaded:
        """Runs in the background job: everything slow (imports, camera, model)."""
        import cv2

        from sentryzero.motion import MotionDetector

        loaded = _Loaded(cv2, self.ctx.camera_factory(self.settings.camera.flip), MotionDetector)
        if cancel.is_set():            # left while the camera opened: free it now, skip the model
            return loaded
        try:
            loaded.detector, loaded.worker = self._load_person()
        except Exception:
            log.exception("Couldn't load the person model; showing movement only")
        return loaded

    def _load_person(self) -> tuple:
        from sentryzero.service import PersonWorker

        detector = self.ctx.detector_factory()
        return detector, PersonWorker(detector, threaded=self.ctx.threaded)

    def _poll_load(self) -> None:
        """Take over what the background loads opened, once they have finished."""
        job = self._job
        if job is not None and job.done:
            self._job, self.loading = None, False
            if job.error is not None:
                log.error("Couldn't open the camera", exc_info=job.error)
                self.error, self.error_hint = camera_error_text(job.error)
            else:
                loaded = job.result
                self._cv2 = loaded.cv2
                self.camera, self.detector, self.worker = loaded.camera, loaded.detector, loaded.worker
                self._apply_check()
                m = self.settings.motion
                self.motion = loaded.motion_cls(m.threshold, m.min_area, m.max_area, m.warmup_frames)
                self.tick_interval_s = 1 / self._ui.preview_fps
        job = self._person_job
        if job is not None and job.done:
            self._person_job = None
            if job.error is not None:
                log.error("Couldn't load the person model", exc_info=job.error)
            else:
                self.detector, self.worker = job.result
                self._apply_check()        # CHK may have changed while it loaded

    def _apply_check(self) -> None:
        if self.detector is not None:
            self.detector.confidence = self.settings.person.confidence

    def _drop_person(self) -> None:
        job, self._person_job = self._person_job, None
        if job is not None:            # still loading: closed when it arrives (unless PERSON ON takes it back)
            job.cancel(_release_person)
            self._dropped_person_job = job
        worker, self.worker = self.worker, None
        self.detector = None
        self.detections, self.last_person_pct, self._detections_at = [], 0, None
        self._prev_people, self.moving = [], False
        if worker is not None:
            _close_quietly(worker.close, "the person check")

    def _release(self) -> None:
        """Close the camera and the person check, and drop the model so its memory is freed."""
        job, self._job = self._job, None
        if job is not None:            # still loading: what it opens is closed when it arrives
            self._cancel.set()
            job.cancel(_release_loaded)
            self.loading = False
        camera, self.camera = self.camera, None
        if camera is not None:
            _close_quietly(camera.close, "the camera")
        self._drop_person()

    def leave(self) -> None:
        self._release()

    def stop(self, fast: bool) -> None:
        self._release()

    # -- updates ----------------------------------------------------------------------------
    def tick(self, now: float) -> bool:
        self._now = now
        self._poll_load()
        if self.camera is not None:
            frame = self.camera.read()
            if frame is not None:
                self._use(frame, now)
        while self._reads and now - self._reads[0] >= 1.0:
            self._reads.popleft()
        if self.worker is not None:
            for _t, detections, _frame in self.worker.poll():
                self._take_result(detections, now)
        if self._detections_at is not None and now - self._detections_at > BOX_HOLD_S:
            self.detections, self.last_person_pct, self._detections_at = [], 0, None
        return True

    def _take_result(self, detections: list, now: float) -> None:
        self.detections, self._detections_at = detections, now
        self.last_person_pct = round(max((d.confidence for d in detections), default=0) * 100)
        if detections:                 # an empty result leaves the comparison as it was
            self.moving = moved(self._prev_people, detections)
            self._prev_people = list(detections)

    def _use(self, frame, now: float) -> None:
        self.frame = frame
        self._reads.append(now)
        m = self.settings.motion
        cv2 = self._cv2
        small = cv2.resize(frame, (m.analysis_width, m.analysis_height))
        moving = self.motion.update(cv2.cvtColor(small, cv2.COLOR_BGR2GRAY))
        check_due = self._checked_at is None or now - self._checked_at >= self.settings.person.check_interval_s
        if moving and check_due and self.worker is not None and not self.worker.busy:
            self.worker.submit(frame, now)
            self._checked_at = now

    # -- keys -------------------------------------------------------------------------------
    def on_key(self, event) -> Nav:
        k = event.key
        if k in (keys.ESC, keys.SOFT5):
            return POP
        if self.loading:               # only BACK while the camera loads
            return STAY
        if k in (keys.SOFT1, keys.SOFT2) and self.camera is None:   # no picture: no model for nothing
            return STAY
        if k == keys.SOFT1:
            self.person_on = not self.person_on
            if self.person_on:
                dropped, self._dropped_person_job = self._dropped_person_job, None
                if dropped is not None and dropped.reclaim():     # quick OFF/ON: keep the load under way
                    self._person_job = dropped
                else:
                    self._person_job = BackgroundJob(self._load_person, threaded=self.ctx.threaded)
                self._poll_load()
            else:
                self._drop_person()
        elif k == keys.SOFT2 and self.person_on:
            self._save(person_pct=lambda ui: next_step(PERSON_STEPS, ui.person_pct))
            self._apply_check()
        elif k == keys.SOFT3:
            ui = self._save(preview_fps=lambda ui: next_step(PREVIEW_FPS_STEPS, ui.preview_fps))
            self.tick_interval_s = 1 / ui.preview_fps
        elif k == keys.SOFT4:
            self._save(sensitivity=lambda ui: next_sensitivity(ui.sensitivity))
            if self.camera is not None:   # keep the learned background: only the limits change
                self.motion.threshold = self.settings.motion.threshold
                self.motion.min_area = self.settings.motion.min_area
        return STAY

    def _save(self, **changes):
        """Step saved values (shared with Setup) and apply them to this screen's settings."""
        ui = self.ctx.ui_store.load()              # fresh: Setup may have changed it
        for name, step in changes.items():
            setattr(ui, name, step(ui))
        self.ctx.ui_store.save(ui)
        self._ui = ui
        self.settings = apply_ui_settings(self.ctx.settings, ui)
        return ui

    def soft_labels(self) -> list[SoftKey | str]:
        ui = self._ui
        return [SoftKey("PRS", "ON" if self.person_on else "OFF"), SoftKey("CHK", str(ui.person_pct)),
                SoftKey("FPS", str(ui.preview_fps), value_first=True),
                SoftKey("SNS", SENS_LABELS.get(ui.sensitivity, ui.sensitivity)), "BACK"]

    # -- drawing ----------------------------------------------------------------------------
    def render(self, status):
        img = theme.new_frame()
        if self.frame is not None:
            h, w = self.frame.shape[:2]
            x0, y0, pw, ph = fit_picture(w, h)
            small = self._cv2.resize(self.frame, (pw, ph), interpolation=self._cv2.INTER_AREA)
            img.paste(Image.fromarray(small[:, :, ::-1].copy()), (x0, y0))   # BGR -> RGB
            self._draw_people(img, (x0, y0, pw, ph), (w, h))
        elif self.error:
            draw_text_center(img, self.error, 62, 13, theme.ORANGE)
            draw_text_center(img, self.error_hint, 84, 12, theme.DIM)
        elif self.loading or self.camera is None:
            draw_loading(img, "STARTING CAMERA", self._now)
        if self.camera is not None:
            self._draw_status(img)
        draw_top_bar(img, self.title, status)
        ready, cam = not self.loading, self.camera is not None
        draw_soft_keys(img, self.soft_labels(),
                       enabled=[ready and cam, ready and cam and self.person_on, ready, ready, True])
        return img

    def _draw_people(self, img: Image.Image, picture: tuple, frame_size: tuple) -> None:
        x0, y0, pw, ph = picture
        fw, fh = frame_size
        d = ImageDraw.Draw(img)
        font = theme.font(theme.TEXT_PX)
        blocked = [self._status_box()] if self.camera is not None else []
        placed = []
        for p in self.detections:                               # every box first, so no line cuts a label
            x1, x2 = (min(x0 + pw - 1, x0 + round(v * pw / fw)) for v in (p.x1, p.x2))
            y1, y2 = (min(y0 + ph - 1, y0 + round(v * ph / fh)) for v in (p.y1, p.y2))
            d.rectangle((x1, y1, x2, y2), outline=theme.FG)
            placed.append((p, x1, y1))
        for p, x1, y1 in sorted(placed, key=lambda t: -t[0].confidence):     # surest label gets the best place
            label = self._person_label(p)
            lw, lh = theme.text_width(label, theme.TEXT_PX) + 5, theme.TEXT_PX + 3
            lx = max(0, min(x1, theme.W - 1 - lw))
            ly = max(theme.TOP_H, min(y1, theme.SOFT_TOP - 1 - lh))
            while True:
                hit = next((b for b in blocked if lx <= b[2] and lx + lw >= b[0]
                            and ly <= b[3] and ly + lh >= b[1]), None)
                if hit is None:
                    break
                ly = hit[3] + 1                                  # just below what is in the way
            if ly + lh > theme.SOFT_TOP - 1:
                continue                                         # no free spot: skip this label, keep its box
            box = (lx, ly, lx + lw, ly + lh)
            blocked.append(box)
            d.rectangle(box, fill=theme.FG)
            d.text((lx + 3, ly), label, font=font, fill=theme.BG)

    def _person_label(self, p) -> str:
        return f"PERSON {round(p.confidence * 100)}% · {'MOVING' if self.moving else 'STILL'}"

    def _person_text(self) -> str:
        if not self.person_on:
            return "PERSON OFF"
        if self._person_job is not None:
            return "PERSON ..."
        if self.worker is None:
            return "NO PERSON MODEL"
        return f"PERSON {self.last_person_pct}%"

    def _status_text(self) -> str:
        return f"MOVE {round(self.motion.last_ratio * 100)}% · {self._person_text()} · {len(self._reads)} FPS"

    def _status_box(self) -> tuple[int, int, int, int]:
        """The black box behind the status line (left, top, right, bottom)."""
        x, y = 4, theme.TOP_H + 3
        return x, y, x + theme.text_width(self._status_text(), theme.TEXT_PX) + 9, y + theme.TEXT_PX + 4

    def _draw_status(self, img: Image.Image) -> None:
        box = self._status_box()
        d = ImageDraw.Draw(img)
        d.rectangle(box, fill=theme.BG)
        d.text((box[0] + 5, box[1] + 1), self._status_text(), font=theme.font(theme.TEXT_PX), fill=theme.FG)
