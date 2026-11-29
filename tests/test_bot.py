from sentryzero.bot import HELP_TEXT, CommandRouter, Reply
from sentryzero.mute import MUTE_USAGE
from sentryzero.pairing import PairingCodes

OWNER = 42
STRANGER = 99


class FakeActions:
    def __init__(self, snap=b"\xff\xd8jpg"):
        self.chats = {OWNER}
        self.calls = []
        self.snap = snap

    def arm(self):
        self.calls.append("arm")

    def disarm(self):
        self.calls.append("disarm")

    def snapshot(self):
        return self.snap

    def status_text(self):
        return "Armed: yes"

    def authorized_chats(self):
        return set(self.chats)

    def add_chat(self, chat_id):
        self.calls.append(("add", chat_id))
        self.chats.add(chat_id)

    def mute(self, minutes):
        self.calls.append(("mute", minutes))
        return f"muted {minutes}"

    def unmute(self):
        self.calls.append("unmute")
        return "unmuted"


def upd(chat, text):
    return {"update_id": 1, "message": {"chat": {"id": chat}, "text": text}}


def router(actions=None, pairing=None):
    actions = actions or FakeActions()
    return CommandRouter(pairing or PairingCodes(), actions, now_text=lambda: "14:32:05"), actions


def test_stranger_is_ignored():
    r, _ = router()
    assert r.handle_update(upd(STRANGER, "/status")) == []
    assert r.handle_update(upd(STRANGER, "/arm")) == []


def test_stranger_start_gets_pairing_hint():
    r, _ = router()
    assert r.handle_update(upd(STRANGER, "/start")) == [Reply(STRANGER, text=(
        "👋 This is a SentryZero camera. To link this chat, open pairing on the device and send /pair <code>."))]


def test_pair_with_valid_code_adds_chat():
    pairing = PairingCodes()
    code = pairing.open()
    r, actions = router(pairing=pairing)
    assert r.handle_update(upd(STRANGER, f"/pair {code}")) == [
        Reply(STRANGER, text="✅ Paired. You'll get alerts here. Send /help for commands.")]
    assert ("add", STRANGER) in actions.calls


def test_pair_wrong_code():
    pairing = PairingCodes()
    code = pairing.open()
    wrong = "000000" if code != "000000" else "111111"
    r, actions = router(pairing=pairing)
    assert r.handle_update(upd(STRANGER, f"/pair {wrong}")) == [Reply(STRANGER, text="❌ Wrong or expired code.")]
    assert r.handle_update(upd(STRANGER, "/pair")) == [Reply(STRANGER, text="❌ Wrong or expired code.")]
    assert STRANGER not in actions.chats


def test_arm_disarm_status_snap():
    r, actions = router()
    assert r.handle_update(upd(OWNER, "/arm")) == [Reply(OWNER, text="🟢 Armed.")]
    assert r.handle_update(upd(OWNER, "/disarm")) == [Reply(OWNER, text="⚪ Disarmed.")]
    assert actions.calls == ["arm", "disarm"]
    assert r.handle_update(upd(OWNER, "/status")) == [Reply(OWNER, text="Armed: yes")]
    assert r.handle_update(upd(OWNER, "/snap")) == [
        Reply(OWNER, photo=b"\xff\xd8jpg", caption="📷 Snapshot · 14:32:05")]
    assert r.handle_update(upd(OWNER, "/pair 123456")) == [Reply(OWNER, text="This chat is already paired.")]
    r2, _ = router(FakeActions(snap=None))
    assert r2.handle_update(upd(OWNER, "/snap")) == [Reply(OWNER, text="Camera not ready.")]


def test_command_with_botname_suffix():
    r, actions = router()
    assert r.handle_update(upd(OWNER, "/arm@MyCamBot")) == [Reply(OWNER, text="🟢 Armed.")]


def test_unknown_command_gets_help():
    r, _ = router()
    assert r.handle_update(upd(OWNER, "/dance")) == [Reply(OWNER, text=HELP_TEXT)]
    assert r.handle_update(upd(OWNER, "/help")) == [Reply(OWNER, text=HELP_TEXT)]
    assert HELP_TEXT == ("SentryZero commands:\n/arm – start watching\n/disarm – stop watching\n"
                         "/snap – photo right now\n/status – camera status\n"
                         "/get – a recording: /get 14:12, or /get for the latest\n"
                         "/mute – hold back person alerts for 1 h (/mute 30m, /mute 2h)\n"
                         "/unmute – send person alerts again")


def test_non_text_updates_are_ignored():
    r, _ = router()
    assert r.handle_update({"update_id": 2, "edited_message": {}}) == []
    assert r.handle_update({"update_id": 3, "message": {"chat": {"id": OWNER}, "photo": []}}) == []


# -- final review fixes ------------------------------------------------------------------------

def test_poller_drops_commands_sent_before_it_opened():
    from sentryzero.bot import BotPoller

    class Client:
        def get_updates(self, offset=None, timeout_s=30):
            return [{"update_id": 1, "message": {"chat": {"id": 7}, "date": 1000, "text": "/disarm"}},
                    {"update_id": 2, "message": {"chat": {"id": 7}, "date": 2000, "text": "/arm"}}]

    class Router:
        def __init__(self):
            self.seen = []

        def handle_update(self, update):
            self.seen.append(update["update_id"])
            return []

    r = Router()
    poller = BotPoller(Client(), r, ignore_before=1500.0)
    poller.poll_once()
    assert r.seen == [2] and poller.offset == 3      # the old /disarm is skipped, not left for later


# -- /mute and /unmute ---------------------------------------------------------------------------

def test_router_mute_commands():
    r, actions = router()
    assert r.handle_update(upd(OWNER, "/mute")) == [Reply(OWNER, text="muted 60")]
    assert r.handle_update(upd(OWNER, "/mute@SentryZeroBot 30m")) == [Reply(OWNER, text="muted 30")]
    assert r.handle_update(upd(OWNER, "/MUTE 2h")) == [Reply(OWNER, text="muted 120")]
    assert actions.calls == [("mute", 60), ("mute", 30), ("mute", 120)]
    assert r.handle_update(upd(OWNER, "/mute 3d")) == [Reply(OWNER, text=MUTE_USAGE)]
    assert r.handle_update(upd(OWNER, "/mute 0")) == [Reply(OWNER, text=MUTE_USAGE)]
    assert len(actions.calls) == 3                   # bad input changes nothing
    assert r.handle_update(upd(OWNER, "/unmute")) == [Reply(OWNER, text="unmuted")]
    assert r.handle_update(upd(OWNER, "/unmute@SentryZeroBot")) == [Reply(OWNER, text="unmuted")]
    assert actions.calls[3:] == ["unmute", "unmute"]


def test_mute_reads_a_length_written_with_a_space():
    r, actions = router()
    assert r.handle_update(upd(OWNER, "/mute 2 h")) == [Reply(OWNER, text="muted 120")]
    assert r.handle_update(upd(OWNER, "/mute 30 m")) == [Reply(OWNER, text="muted 30")]
    assert r.handle_update(upd(OWNER, "/mute")) == [Reply(OWNER, text="muted 60")]
    assert r.handle_update(upd(OWNER, "/mute 2 h 5")) == [Reply(OWNER, text=MUTE_USAGE)]
    assert actions.calls == [("mute", 120), ("mute", 30), ("mute", 60)]


def test_strangers_cannot_mute_or_unmute():
    r, actions = router()
    assert r.handle_update(upd(STRANGER, "/mute")) == []
    assert r.handle_update(upd(STRANGER, "/mute 30m")) == []
    assert r.handle_update(upd(STRANGER, "/unmute")) == []
    assert actions.calls == []


def test_help_lists_mute():
    r, _ = router()
    lines = r.handle_update(upd(OWNER, "/help"))[0].text.split("\n")
    assert "/mute – hold back person alerts for 1 h (/mute 30m, /mute 2h)" in lines
    assert "/unmute – send person alerts again" in lines
