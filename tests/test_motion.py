from helpers import noise_gray, with_square

from sentryzero.motion import MotionDetector


def warm(md, n=10):
    for i in range(n):
        assert md.update(noise_gray(240, 320, seed=i)) is False


def test_warmup_never_reports_motion():
    md = MotionDetector()
    for i in range(10):
        assert md.update(with_square(noise_gray(240, 320, seed=i), 10 * i, 50, 60, 255)) is False


def test_static_noise_is_not_motion():
    md = MotionDetector()
    warm(md)
    assert not any(md.update(noise_gray(240, 320, seed=100 + i)) for i in range(50))


def test_moving_square_is_motion_once_it_shows_in_two_frames_in_a_row():
    md = MotionDetector()
    warm(md)
    assert md.update(with_square(noise_gray(240, 320, seed=98), 100, 80, 40, 255)) is False
    assert md.update(with_square(noise_gray(240, 320, seed=99), 104, 80, 40, 255)) is True
    assert md.update(with_square(noise_gray(240, 320, seed=97), 108, 80, 40, 255)) is True


def test_one_damaged_frame_is_not_motion():
    # Seen with a USB webcam in a VMware VM: single frames whose bottom strip is garbage.
    md = MotionDetector()
    warm(md)
    damaged = noise_gray(240, 320, seed=98)
    damaged[200:] = 20
    assert md.update(damaged) is False
    assert md.update(noise_gray(240, 320, seed=99)) is False


def test_tiny_blob_is_ignored():
    md = MotionDetector()
    warm(md)
    assert md.update(with_square(noise_gray(240, 320, seed=99), 100, 80, 10, 255)) is False


def test_lights_switching_on_is_ignored_and_rebaselines():
    md = MotionDetector()
    warm(md)
    assert md.update(noise_gray(240, 320, base=180, seed=200)) is False
    assert md.update(noise_gray(240, 320, base=180, seed=201)) is False
