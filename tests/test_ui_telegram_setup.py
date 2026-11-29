from ui_fakes import fake_ctx

from sentryzero.pairing import PairingCodes
from sentryzero.state import State
from sentryzero.telegram import TelegramAuthError
from sentryzero.ui import keys
from sentryzero.ui.keys import KeyEvent
from sentryzero.ui.screen import POP
from sentryzero.ui.screens.telegram_setup import PairingScreen, TelegramScreen, TokenEntryScreen


class Client:
    def __init__(self, token, updates=None):
        self.token, self.updates, self.sent = token, list(updates or []), []

    def get_me(self):
        if self.token == "bad":
            raise TelegramAuthError("no")
        return {"username": "CamBot"}

    def get_updates(self, offset=None, timeout_s=30):
        return [self.updates.pop(0)] if self.updates else []

    def send_message(self, chat_id, text):
        self.sent.append((chat_id, text))


class FixedRng:
    def randrange(self, n):
        return 482913


def type_text(s, text):
    for ch in text:
        s.on_key(KeyEvent(keys.CHAR, ch))


def test_token_entry_saves_token_and_clears_old_chats(tmp_path):
    ctx = fake_ctx(tmp_path, make_client=Client, threaded=False)
    ctx.store.save(State("old", [42], True))
    s = TokenEntryScreen()
    s.enter(ctx)
    assert ctx.text_mode_calls == [True]
    type_text(s, "123:ABC")
    s.on_key(KeyEvent(keys.DEL))
    type_text(s, "D")
    s.on_key(KeyEvent(keys.OK))
    s.tick(1.0)
    assert ctx.store.load().bot_token == "123:ABD" and ctx.store.load().chat_ids == []
    assert "TOKEN OK" in s.message and s.tick(2.0)
    s.render(None)
    assert s.on_key(KeyEvent(keys.ESC)) == POP
    s.leave()
    assert ctx.text_mode_calls == [True, False]


def test_rejected_token_is_not_saved(tmp_path):
    ctx = fake_ctx(tmp_path, make_client=Client, threaded=False)
    s = TokenEntryScreen()
    s.enter(ctx)
    type_text(s, "bad")
    s.on_key(KeyEvent(keys.OK))
    s.tick(1.0)
    assert ctx.store.load().bot_token is None and "REJECTED" in s.message


def test_pairing_adds_the_chat_that_sends_the_code(tmp_path):
    ctx = fake_ctx(tmp_path, threaded=False)
    ctx.store.save(State("123:abc", [], True))
    upd = {"update_id": 1, "message": {"chat": {"id": 7}, "text": "/pair 482913"}}
    ctx.make_client = lambda token: Client(token, [upd])
    s = PairingScreen(pairing=PairingCodes(rng=FixedRng()))
    s.enter(ctx)
    assert s.code == "482913"
    s.poll_once()
    assert ctx.store.load().chat_ids == [7] and s.paired
    s.render(None)


def test_telegram_screen_lists_items_and_opens_token_entry(tmp_path):
    ctx = fake_ctx(tmp_path)
    t = TelegramScreen()
    t.enter(ctx)
    assert [i.title for i in t.items()] == ["BOT TOKEN", "PAIR A PHONE", "PAIRED CHATS"]
    nav = t.on_key(KeyEvent(keys.SOFT3))
    assert isinstance(nav.screen, TokenEntryScreen)
    t.render(None)


def test_mute_and_unmute_during_pairing_just_say_it_is_being_set_up(tmp_path):
    # A phone that is already paired may send /mute while another one pairs: a reply, no change.
    from sentryzero.bot import CommandRouter
    from sentryzero.state import StateStore
    from sentryzero.ui.screens.telegram_setup import _PairingActions

    store = StateStore(tmp_path / "state.json")
    store.save(State("123:abc", [42], True))
    router = CommandRouter(PairingCodes(), _PairingActions(store))
    for text in ("/mute 30m", "/unmute"):
        replies = router.handle_update({"update_id": 1, "message": {"chat": {"id": 42}, "text": text}})
        assert [r.text for r in replies] == ["SentryZero is being set up."]
    assert store.load() == State("123:abc", [42], True)


def test_token_entry_turns_text_mode_off_while_help_covers_it(tmp_path):
    ctx = fake_ctx(tmp_path)
    s = TokenEntryScreen()
    s.enter(ctx)
    assert ctx.text_mode_calls == [True]
    s.pause()
    assert ctx.text_mode_calls == [True, False]
    s.resume()
    assert ctx.text_mode_calls == [True, False, True]


def test_telegram_screens_follow_text_rules(tmp_path, drawn_texts):
    from text_rules import assert_text_rules
    ctx = fake_ctx(tmp_path, make_client=Client, threaded=False)
    for token in (None, "123:abc"):
        ctx.store.save(State(token, [7, 8], True))
        t = TelegramScreen()
        t.enter(ctx)
        for sel in range(3):
            t.selected = sel
            drawn_texts.clear()
            t.render(None)
            assert_text_rules(drawn_texts)
    s = TokenEntryScreen()
    s.enter(ctx)
    drawn_texts.clear()
    s.render(None)
    assert_text_rules(drawn_texts)
    type_text(s, "9" * 100)
    drawn_texts.clear()
    s.render(None)
    assert_text_rules(drawn_texts)
    s.message = "CHECKING..."
    s.text = "bad"
    for message in ("CHECKING...", "TOKEN REJECTED", "NO INTERNET, TRY AGAIN"):
        s.message = message
        drawn_texts.clear()
        s.render(None)
        assert_text_rules(drawn_texts)
    s.done, s.message = True, "TOKEN OK · @" + "b" * 32
    drawn_texts.clear()
    s.render(None)
    assert_text_rules(drawn_texts)
    assert [d for d in drawn_texts if d.text == "PRESS ANY KEY" and d.size == 12 and d.y == 147]
    s.message = "TOKEN OK · @" + "b" * 60                 # longer than any real bot name: clipped, still fits
    drawn_texts.clear()
    s.render(None)
    assert_text_rules(drawn_texts)
    assert any(d.text.startswith("TOKEN OK") and d.text.endswith("…") for d in drawn_texts)


def test_pairing_screen_follows_text_rules(tmp_path, drawn_texts):
    from text_rules import assert_text_rules
    ctx = fake_ctx(tmp_path, threaded=False)
    ctx.store.save(State("123:abc", [], True))
    p = PairingScreen(PairingCodes(rng=FixedRng()))
    p.enter(ctx)
    drawn_texts.clear()
    p.render(None)
    assert_text_rules(drawn_texts)
    assert [d for d in drawn_texts if d.text == "482913" and d.size == 28]
    p.paired = True
    drawn_texts.clear()
    p.render(None)
    assert_text_rules(drawn_texts)
    p.paired = False
    p._pairing.close()
    drawn_texts.clear()
    p.render(None)
    assert_text_rules(drawn_texts)
    assert [d for d in drawn_texts if d.text == "CODE EXPIRED"]
