from collections import namedtuple

from sentryzero.movement import moved

B = namedtuple("B", "x1 y1 x2 y2")
P = B(100, 100, 200, 300)


def test_small_shifts_are_still():           # typing, small head movements
    assert not moved([P], [B(105, 110, 205, 310)])


def test_walking_and_standing_up_move():
    assert moved([P], [B(100, 160, 200, 360)])           # centre down 60 > 0.25 x 200
    assert moved([P], [B(100, 0, 200, 300)])             # height x 1.5


def test_empty_or_unchanged_never_moves():
    assert not moved([], [P]) and not moved([P], []) and not moved([P], [P])


def test_one_of_two_people_moving_counts():
    other = B(400, 100, 500, 300)
    assert moved([P, other], [P, B(400, 200, 500, 400)])
