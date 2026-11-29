"""The app's one Telegram sender: photos (Test camera) and clips (Recorded) go out in the background.

Every screen uses the same sender, made on first use, so an upload keeps going after its screen
closes and the app never runs more than one sender thread.
"""

from __future__ import annotations

from sentryzero.clips import mark_sent

NOT_READY = ("NOT_SET", "NO_CHAT", "REJECTED")   # Telegram states where sending can't work


def telegram_ready(ctx) -> bool:
    """False when there's no bot token, no paired phone, or Telegram rejected the token."""
    state = ctx.health.current().state if ctx.health else "NOT_SET"
    return state not in NOT_READY


def app_sender(ctx):
    """The shared background Notifier, started the first time a screen needs it.

    It's made again when the bot token was replaced in Setup, so nothing goes out with an old
    (perhaps revoked) token.
    """
    from sentryzero.notifier import Notifier

    store = ctx.store
    token = store.load().bot_token
    made_for, sender = ctx.extra.get("sender", (None, None))
    if sender is not None and made_for == token:
        return sender
    if sender is not None:
        sender.stop(flush_timeout_s=0, join_timeout_s=0)   # what's left was meant for the old bot
    sender = Notifier(ctx.make_client(token), chats=lambda: list(store.load().chat_ids), on_sent=mark_sent)
    sender.start()
    ctx.extra["sender"] = (token, sender)
    return sender
