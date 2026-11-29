from sentryzero.state import State
from sentryzero.telegram import TelegramAuthError, TelegramError
from sentryzero.telegram_health import NO_CHAT, NOT_SET, OFFLINE, OK, REJECTED, TelegramHealth, check_telegram


class C:
    def __init__(self, exc=None):
        self.exc = exc

    def get_me(self):
        if self.exc:
            raise self.exc
        return {"username": "CamBot"}


def test_health_states():
    assert check_telegram(State(), lambda t: C()).state == NOT_SET
    assert check_telegram(State("t", []), lambda t: C()).state == NO_CHAT
    assert check_telegram(State("t", [1]), lambda t: C(TelegramAuthError("x"))).state == REJECTED
    assert check_telegram(State("t", [1]), lambda t: C(TelegramError("x"))).state == OFFLINE
    assert check_telegram(State("t", [1]), lambda t: C()) == TelegramHealth(OK, "CamBot")


# -- final review fixes ------------------------------------------------------------------------

def test_pairing_and_token_changes_show_without_a_new_check(tmp_path):
    from sentryzero.state import StateStore
    from sentryzero.telegram_health import CHECKING, TelegramHealthChecker

    store = StateStore(tmp_path / "state.json")
    store.save(State("t", []))
    checker = TelegramHealthChecker(store, lambda t: C(), threaded=False)
    checker.refresh()
    assert checker.current().state == NO_CHAT
    store.save(State("t", [7]))                       # a phone was just paired
    assert checker.current() == TelegramHealth(OK, "CamBot")
    store.save(State("new", [7]))                     # a new token, not checked yet
    assert checker.current().state == CHECKING
    store.save(State("", []))
    assert checker.current().state == NOT_SET
