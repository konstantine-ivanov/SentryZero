import re

from sentryzero.pairing import PairingCodes


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


def test_code_is_six_digits():
    assert re.fullmatch(r"\d{6}", PairingCodes(clock=Clock()).open())


def test_code_works_once():
    p = PairingCodes(clock=Clock())
    code = p.open()
    assert p.try_code(code) is True
    assert p.try_code(code) is False


def test_expires():
    clock = Clock()
    p = PairingCodes(clock=clock)
    code = p.open()
    clock.t = 600.0
    assert p.try_code(code) is False and not p.active


def test_closes_after_five_wrong():
    p = PairingCodes(clock=Clock())
    code = p.open()
    wrong = "000000" if code != "000000" else "111111"
    for _ in range(5):
        assert p.try_code(wrong) is False
    assert p.try_code(code) is False and not p.active


def test_non_ascii_guess_is_just_wrong():
    p = PairingCodes(clock=Clock())
    p.open()
    assert p.try_code("😀١٢٣") is False and p.active


def test_inactive_rejects():
    p = PairingCodes(clock=Clock())
    assert not p.active and p.try_code("123456") is False
