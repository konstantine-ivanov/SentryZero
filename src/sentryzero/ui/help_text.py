"""The help texts and the word wrapping for the help pages (no OpenCV, no camera)."""

from __future__ import annotations

from dataclasses import dataclass

from sentryzero.ui import theme


@dataclass(frozen=True)
class HelpTopic:
    key: str
    title: str
    text: str


TOPICS: tuple[HelpTopic, ...] = (
    HelpTopic("start", "GETTING STARTED", "\n".join((
        "1. In Telegram, open @BotFather, send /newbot and copy the token it gives you.",
        "2. Here, open SETUP > TELEGRAM > BOT TOKEN. Type the token and press OK.",
        "3. Choose PAIR A PHONE and send the line it shows to your bot.",
        "Then open START WATCH and press ON.",
    ))),
    HelpTopic("watch", "WATCHING AND MODES", "\n".join((
        "START WATCH: press ON to start. Clips are saved on this device. "
        "Your phone gets a photo and the clip when a person is seen.",
        "WATCH MODE (in Setup):",
        "MOTION: any movement records.",
        "PEOPLE: only people record, for as long as they stay.",
        "The screen goes dark after a while. Any key wakes it.",
        "BACK stops watching. Nothing watches when the app is closed.",
    ))),
    HelpTopic("testcam", "TEST CAMERA", "\n".join((
        "The live picture, to aim and tune. Nothing is recorded.",
        "PRS: person check on or off.",
        "CHK: how sure (%) before an alert.",
        "FPS: pictures per second.",
        "SNS: motion sensitivity.",
        "CHK, FPS and SNS are saved and used by START WATCH.",
    ))),
    HelpTopic("keys", "KEYS", "\n".join((
        "4 5 6 7 8: the buttons shown above them.",
        "F X Z C: up, down, left, right.",
        "OK: open. ESC: back.",
        "Hold ESC for 3 s to close the app.",
        "fn + H: help for the screen you are on.",
        "fn + J: save a screenshot.",
        "del: delete (press twice).",
    ))),
    HelpTopic("telegram", "TELEGRAM COMMANDS", "\n".join((
        "/arm: start watching",
        "/disarm: stop watching",
        "/snap: a photo now",
        "/status: how it is doing",
        "/mute: quiet for 1 hour (/mute 30m)",
        "/unmute: alerts again",
        "/get: send a recording (/get 14:12)",
        "The bot answers while START WATCH is open.",
    ))),
    HelpTopic("clips", "RECORDINGS AND STORAGE", "\n".join((
        "RECORDED lists your clips, newest first. PLAY, SEND to Telegram, or press del twice to delete.",
        "Clips are kept in ~/Videos/SentryZero.",
        "SentryZero uses up to 4 GB (STORAGE LIMIT in Setup). Past the limit the oldest clips are deleted.",
        "Telegram warns you at 80, 90 and 95% full.",
    ))),
    HelpTopic("privacy", "PRIVACY", "\n".join((
        "Everything runs on this device: the camera, the person check and the recording.",
        "No cloud and no account, only your own Telegram bot.",
        "Only phones you pair can control it.",
        "Photos and clips go only to your paired chats.",
    ))),
)

HELP_TEXT_W = theme.W - 12


def topic(key: str) -> HelpTopic:
    for t in TOPICS:
        if t.key == key:
            return t
    raise KeyError(key)


def _split_long(word: str, size: int, max_w: int) -> list[str]:
    pieces, cur = [], ""
    for ch in word:
        if cur and theme.text_width(cur + ch, size) > max_w:
            pieces.append(cur)
            cur = ""
        cur += ch
    return pieces + [cur]


def wrap(text: str, size: int = 12, max_w: int = HELP_TEXT_W) -> list[str]:
    """Lines no wider than max_w. Each newline starts a new line; words wrap greedily."""
    lines: list[str] = []
    for paragraph in text.split("\n"):
        cur = ""
        for word in paragraph.split():
            trial = f"{cur} {word}" if cur else word
            if theme.text_width(trial, size) <= max_w:
                cur = trial
                continue
            if cur:
                lines.append(cur)
            parts = _split_long(word, size, max_w)
            lines.extend(parts[:-1])
            cur = parts[-1]
        lines.append(cur)
    return lines
