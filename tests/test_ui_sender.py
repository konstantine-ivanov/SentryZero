from ui_fakes import fake_ctx

from sentryzero.state import State
from sentryzero.ui.sender import app_sender


def test_one_sender_for_the_app_and_a_new_one_after_the_token_changes(tmp_path):
    tokens = []
    ctx = fake_ctx(tmp_path, make_client=lambda token: tokens.append(token) or token)
    ctx.store.save(State(bot_token="111:OLD", chat_ids=[42]))
    first = app_sender(ctx)
    assert app_sender(ctx) is first and tokens == ["111:OLD"]
    ctx.store.save(State(bot_token="222:NEW"))       # Setup -> Telegram: a new bot token
    second = app_sender(ctx)
    assert second is not first and tokens == ["111:OLD", "222:NEW"]
    assert first._thread is None                      # the old sender was stopped
    second.stop()
