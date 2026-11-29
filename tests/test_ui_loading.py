import errno
import threading

from sentryzero.ui import theme
from sentryzero.ui.loading import BackgroundJob, camera_error_text, draw_loading


def test_job_runs_inline_when_not_threaded():
    job = BackgroundJob(lambda: 42, threaded=False)
    assert job.done and job.result == 42 and job.error is None


def test_job_keeps_the_error():
    def boom():
        raise RuntimeError("no camera")
    job = BackgroundJob(boom, threaded=False)
    assert job.done and job.result is None and isinstance(job.error, RuntimeError)


def test_cancel_before_the_end_releases_the_result_when_it_arrives():
    go, released = threading.Event(), []
    job = BackgroundJob(lambda: go.wait(2) and "camera", threaded=True)
    job.cancel(released.append)
    assert released == []
    go.set()
    for _ in range(100):
        if released:
            break
        threading.Event().wait(0.02)
    assert released == ["camera"]


def test_cancel_after_the_end_releases_at_once():
    released = []
    job = BackgroundJob(lambda: "camera", threaded=False)
    job.cancel(released.append)
    assert released == ["camera"]


def test_bar_moves():
    a, b = theme.new_frame(), theme.new_frame()
    draw_loading(a, "STARTING CAMERA", 0.0)
    draw_loading(b, "STARTING CAMERA", 0.4)
    assert a.tobytes() != b.tobytes()
    assert theme.ORANGE in {a.getpixel((x, y)) for x in range(320) for y in range(60, 100)}


def test_camera_error_texts():
    class Busy(Exception):
        busy = True
    try:
        try:
            raise OSError(errno.ENOMEM, "Cannot allocate memory")
        except OSError as inner:
            raise RuntimeError("The camera opened but couldn't start.") from inner
    except RuntimeError as exc:
        full = exc
    assert camera_error_text(Busy()) == ("CAMERA BUSY", "CLOSE OTHER CAMERA APPS")
    assert camera_error_text(full) == ("CAMERA MEMORY FULL", "RESTART THE DEVICE")
    assert camera_error_text(ValueError()) == ("CAMERA DIDN'T START", "PRESS BACK AND TRY AGAIN")


def test_a_cancelled_job_can_be_taken_back_while_it_runs():
    go, released = threading.Event(), []
    job = BackgroundJob(lambda: go.wait(2) and "model", threaded=True)
    job.cancel(released.append)
    assert job.reclaim() is True
    go.set()
    for _ in range(100):
        if job.done:
            break
        threading.Event().wait(0.02)
    threading.Event().wait(0.05)
    assert job.result == "model" and released == []
    done = BackgroundJob(lambda: "model", threaded=False)
    done.cancel(released.append)
    assert done.reclaim() is False and released == ["model"]
