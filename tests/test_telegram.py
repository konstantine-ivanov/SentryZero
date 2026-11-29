import json

import pytest
import requests

from sentryzero.telegram import (
    MAX_UPLOAD_BYTES,
    TelegramAuthError,
    TelegramChatError,
    TelegramClient,
    TelegramConflict,
    TelegramError,
    TelegramMessageGone,
    TelegramNotModified,
)

TOKEN = "123:SECRET"
BASE = "https://api.telegram.org"


class FakeResponse:
    def __init__(self, status=200, body=None):
        self.status_code = status
        self._body = {"ok": True, "result": True} if body is None else body

    def json(self):
        return self._body


class FakeSession:
    def __init__(self, response=None, exc=None):
        self.calls = []
        self.response = response or FakeResponse()
        self.exc = exc

    def post(self, url, data=None, files=None, timeout=None):
        self.calls.append({"url": url, "data": data, "files": files, "timeout": timeout})
        if self.exc:
            raise self.exc
        return self.response


def test_get_updates_posts_long_poll():
    s = FakeSession(FakeResponse(body={"ok": True, "result": [{"update_id": 5}]}))
    assert TelegramClient(TOKEN, session=s).get_updates(offset=5) == [{"update_id": 5}]
    [c] = s.calls
    assert c["url"] == f"{BASE}/bot{TOKEN}/getUpdates"
    assert c["data"] == {"timeout": 30, "allowed_updates": '["message"]', "offset": 5}
    assert c["timeout"] == 40


def test_send_photo_multipart():
    s = FakeSession()
    TelegramClient(TOKEN, session=s).send_photo(42, b"\xff\xd8jpeg", caption="hi")
    [c] = s.calls
    assert c["url"].endswith("/sendPhoto") and c["data"] == {"chat_id": 42, "caption": "hi"}
    assert c["files"] == {"photo": ("snapshot.jpg", b"\xff\xd8jpeg", "image/jpeg")}


def test_send_video_streams_mp4(tmp_path):
    clip = tmp_path / "20261119-143205.mp4"
    clip.write_bytes(b"mp4")
    s = FakeSession()
    TelegramClient(TOKEN, session=s).send_video(42, clip, caption="c")
    [c] = s.calls
    assert c["data"] == {"chat_id": 42, "caption": "c", "supports_streaming": "true"}
    name, _fileobj, mime = c["files"]["video"]
    assert (name, mime) == ("20261119-143205.mp4", "video/mp4")


def test_video_over_limit_never_uploads(tmp_path):
    big = tmp_path / "big.mp4"
    with open(big, "wb") as f:
        f.truncate(MAX_UPLOAD_BYTES + 1)
    s = FakeSession()
    with pytest.raises(ValueError):
        TelegramClient(TOKEN, session=s).send_video(42, big)
    assert s.calls == []


@pytest.mark.parametrize("status,body,exc", [
    (401, {"ok": False, "error_code": 401, "description": "Unauthorized"}, TelegramAuthError),
    (404, {"ok": False, "error_code": 404, "description": "Not Found"}, TelegramAuthError),
    (409, {"ok": False, "error_code": 409, "description": "Conflict"}, TelegramConflict),
])
def test_status_mapping(status, body, exc):
    with pytest.raises(exc):
        TelegramClient(TOKEN, session=FakeSession(FakeResponse(status, body))).get_me()


def test_api_error_carries_description():
    body = {"ok": False, "error_code": 400, "description": "Bad Request: chat not found"}
    with pytest.raises(TelegramError, match="chat not found"):
        TelegramClient(TOKEN, session=FakeSession(FakeResponse(400, body))).send_message(1, "x")


def test_network_error_wrapped_without_token():
    err = requests.ConnectionError(f"Max retries exceeded with url: /bot{TOKEN}/getMe")
    with pytest.raises(TelegramError) as info:
        TelegramClient(TOKEN, session=FakeSession(exc=err)).get_me()
    assert TOKEN not in str(info.value) and "SECRET" not in str(info.value)


def test_repr_hides_token():
    assert TOKEN not in repr(TelegramClient(TOKEN, session=FakeSession()))


def test_blocked_chat_is_a_chat_error():
    from sentryzero.telegram import TelegramChatError

    body = {"ok": False, "error_code": 403, "description": "Forbidden: bot was blocked by the user"}
    with pytest.raises(TelegramChatError):
        TelegramClient(TOKEN, session=FakeSession(FakeResponse(403, body))).send_message(1, "x")


def test_null_client_sends_nothing_and_has_no_updates():
    from sentryzero.telegram import NullTelegramClient

    c = NullTelegramClient()
    c.send_message(1, "x")
    c.send_photo(1, b"jpg", caption="y")
    assert c.get_updates(offset=None, timeout_s=0) == [] and c.get_me() == {"username": ""}


def test_send_message_returns_the_message_and_can_be_silent():
    s = FakeSession(FakeResponse(body={"ok": True, "result": {"message_id": 77}}))
    msg = TelegramClient(TOKEN, session=s).send_message(5, "hi", silent=True)
    assert msg == {"message_id": 77}
    assert s.calls[0]["data"] == {"chat_id": 5, "text": "hi", "disable_notification": "true"}


def test_edit_pin_unpin_post_the_right_fields():
    s = FakeSession()
    c = TelegramClient(TOKEN, session=s)
    c.edit_message_text(5, 77, "new"); c.pin_chat_message(5, 77); c.unpin_chat_message(5, 77)
    assert [x["url"].rsplit("/", 1)[1] for x in s.calls] == ["editMessageText", "pinChatMessage", "unpinChatMessage"]
    assert s.calls[0]["data"] == {"chat_id": 5, "message_id": 77, "text": "new"}
    assert s.calls[1]["data"] == {"chat_id": 5, "message_id": 77, "disable_notification": "true"}
    assert s.calls[2]["data"] == {"chat_id": 5, "message_id": 77}


@pytest.mark.parametrize("description, kind", [
    ("Bad Request: message is not modified: specified new message content ...", TelegramNotModified),
    ("Bad Request: message to edit not found", TelegramMessageGone),
    ("Bad Request: chat not found", TelegramChatError)])
def test_edit_errors_are_told_apart(description, kind):
    s = FakeSession(FakeResponse(400, {"ok": False, "description": description}))
    with pytest.raises(kind) as info:
        TelegramClient(TOKEN, session=s).edit_message_text(5, 77, "x")
    assert type(info.value) is kind


def test_send_photo_can_be_silent_and_returns_the_message():
    s = FakeSession(FakeResponse(body={"ok": True, "result": {"message_id": 7}}))
    result = TelegramClient(TOKEN, session=s).send_photo(42, b"jpeg", caption="c", silent=True)
    assert result == {"message_id": 7}
    assert s.calls[0]["data"]["disable_notification"] == "true"


def test_edit_message_media_posts_an_attached_photo():
    s = FakeSession()
    TelegramClient(TOKEN, session=s).edit_message_media(42, 7, b"jpeg", caption="c")
    [c] = s.calls
    assert c["url"].endswith("/editMessageMedia")
    assert c["data"]["chat_id"] == 42 and c["data"]["message_id"] == 7
    assert json.loads(c["data"]["media"]) == {"type": "photo", "media": "attach://photo", "caption": "c"}
    assert c["files"] == {"photo": ("snapshot.jpg", b"jpeg", "image/jpeg")}
