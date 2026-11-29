import threading

import pytest

from sentryzero.camera_gate import CameraTaken, open_camera_gated


class Cam:
    def __init__(self):
        self.closed = 0
        self.preroll = "buffer"

    def read(self):
        return "frame"

    def close(self):
        self.closed += 1


def test_a_second_open_waits_until_the_first_camera_is_closed():
    lock = threading.Lock()
    first = open_camera_gated(Cam, lock=lock)
    got = []
    t = threading.Thread(target=lambda: got.append(open_camera_gated(Cam, lock=lock)))
    t.start()
    t.join(0.3)
    assert got == []                              # still waiting: one camera at a time
    first.close()
    t.join(2)
    assert len(got) == 1 and got[0].read() == "frame" and got[0].preroll == "buffer"
    got[0].close()


def test_a_failed_open_frees_the_camera_and_closing_twice_is_harmless():
    lock = threading.Lock()

    def broken():
        raise OSError("no camera")

    with pytest.raises(OSError):
        open_camera_gated(broken, lock=lock)
    cam = open_camera_gated(Cam, lock=lock)
    cam.close()
    cam.close()
    assert not lock.locked()


def test_waiting_too_long_says_the_camera_is_busy():
    lock = threading.Lock()
    lock.acquire()
    with pytest.raises(CameraTaken) as err:
        open_camera_gated(Cam, wait_s=0.1, lock=lock)
    assert err.value.busy is True
