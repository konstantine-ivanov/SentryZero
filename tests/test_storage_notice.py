from dataclasses import replace

from sentryzero.storage import StorageUse
from sentryzero.storage_notice import StorageGuard, storage_level, storage_text


def test_levels():
    use = StorageUse(used=79, room=100, limit=100, free=10**9)
    assert storage_level(use, 1) == 0
    assert storage_level(replace(use, used=80), 1) == 80
    assert storage_level(replace(use, used=96), 1) == 95
    assert storage_level(replace(use, used=99), 2) == 100


def test_guard_tells_each_level_once_and_restarts_below_80():
    g = StorageGuard()
    assert g.check(80) == 80 and g.check(90) is None          # one message at a time
    g.delivered(80, True)
    assert g.check(90) == 90
    g.delivered(90, False)                                       # not delivered: tried again
    assert g.check(95) == 95
    g.delivered(95, True)
    assert g.check(95) is None and g.check(90) is None
    assert g.check(0) is None and g.told == 0 and g.check(80) == 80


def test_guard_skips_to_the_highest_level():
    assert StorageGuard().check(100) == 100


def test_storage_texts():
    use = StorageUse(used=3_200_000_000, room=4 * 10**9, limit=4 * 10**9, free=50 * 10**9)
    assert storage_text(use, 80, 15_000_000) == (
        "💾 Storage 80% full · 3.2 of 4 GB used · room for about 53 min of recording. "
        "The oldest clips are deleted once it's full.")
    card = StorageUse(used=2 * 10**9, room=2_600_000_000, limit=4 * 10**9, free=1_600_000_000)
    assert storage_text(card, 100, 15_000_000) == (
        "💾 Storage full (2.6 GB) · deleting the oldest clips to make room for new ones.\n"
        "The memory card is nearly full, so SentryZero can use only 2.6 GB instead of 4 GB.")
