import hashlib

import numpy as np
import pytest

from sentryzero.person import (
    Detection,
    ModelError,
    NanoDetPersonDetector,
    decode_nanodet,
    draw_detections,
    ensure_model,
    letterbox,
)


def synthetic_outputs(order="grouped", cls_id=0, score=0.9):
    levels = [(2704, 52), (676, 26), (169, 13)]
    cls = [np.zeros((1, n, 80), np.float32) for n, _ in levels]
    reg = [np.zeros((1, n, 32), np.float32) for n, _ in levels]
    cls[0][0, 10 * 52 + 20, cls_id] = score             # row 10, col 20 at stride 8
    reg[0][0, 10 * 52 + 20].reshape(4, 8)[:, 2] = 20.0  # every side peaks at bin 2 -> 16 px
    return cls + reg if order == "grouped" else [t for pair in zip(cls, reg) for t in pair]


@pytest.mark.parametrize("order", ["grouped", "interleaved"])
def test_decode_is_order_independent(order):
    [(box, conf, cid)] = decode_nanodet(synthetic_outputs(order))
    assert box == pytest.approx((147.5, 67.5, 179.5, 99.5), abs=0.05)
    assert conf == pytest.approx(0.9) and cid == 0


def test_letterbox_720p():
    img, s, left, top = letterbox(np.zeros((720, 1280, 3), np.uint8))
    assert img.shape == (416, 416, 3) and s == pytest.approx(0.325) and (left, top) == (0, 91)


class FakeNet:
    def __init__(self, outs):
        self.outs = outs

    def setInput(self, blob):
        assert blob.shape == (1, 3, 416, 416)

    def getUnconnectedOutLayersNames(self):
        return ["x"] * 6

    def forward(self, names):
        return self.outs


def test_detect_maps_back_to_frame_and_filters_class():
    frame = np.zeros((720, 1280, 3), np.uint8)
    [d] = NanoDetPersonDetector(None, confidence=0.5, net=FakeNet(synthetic_outputs())).detect(frame)
    # (147.5,67.5,179.5,99.5) in 416-space, scale 0.325, top pad 91; y1 is negative, so it clamps to 0
    assert (d.x1, d.y1, d.x2, d.y2) == (454, 0, 552, 26)
    assert NanoDetPersonDetector(None, net=FakeNet(synthetic_outputs(cls_id=2))).detect(frame) == []  # class 2 = car


def test_ensure_model_rejects_bad_hash(tmp_path):
    def bad(url, dest):
        dest.write_bytes(b"nope")

    with pytest.raises(ModelError):
        ensure_model(tmp_path / "m.onnx", sha256="0" * 64, download=bad)
    assert not (tmp_path / "m.onnx").exists()


def test_ensure_model_skips_download_when_hash_matches(tmp_path):
    p = tmp_path / "m.onnx"
    p.write_bytes(b"ok")
    calls = []
    assert ensure_model(p, sha256=hashlib.sha256(b"ok").hexdigest(), download=lambda u, d: calls.append(u)) == p
    assert calls == []


def test_bundled_model_is_used_without_download(tmp_path):
    bundled = tmp_path / "bundled.onnx"
    bundled.write_bytes(b"ok")
    configured = tmp_path / "cache" / "m.onnx"

    def boom(url, dest):
        raise AssertionError("must not download")

    got = ensure_model(configured, sha256=hashlib.sha256(b"ok").hexdigest(), download=boom, bundled=bundled)
    assert got == bundled
    assert not configured.exists() and not configured.parent.exists()


def test_configured_model_wins_over_bundled(tmp_path):
    bundled = tmp_path / "bundled.onnx"
    bundled.write_bytes(b"ok")
    configured = tmp_path / "m.onnx"
    configured.write_bytes(b"ok")
    sha = hashlib.sha256(b"ok").hexdigest()
    assert ensure_model(configured, sha256=sha, download=lambda u, d: 1 / 0, bundled=bundled) == configured


def test_bundled_model_with_wrong_checksum_is_ignored(tmp_path):
    bundled = tmp_path / "bundled.onnx"
    bundled.write_bytes(b"corrupt")
    configured = tmp_path / "m.onnx"
    calls = []

    def fake(url, dest):
        calls.append(url)
        dest.write_bytes(b"ok")

    got = ensure_model(configured, sha256=hashlib.sha256(b"ok").hexdigest(), download=fake, bundled=bundled)
    assert got == configured and calls and configured.read_bytes() == b"ok"


def test_bundled_model_path_in_package():
    from sentryzero.person import BUNDLED_MODEL, MODEL_FILE
    assert MODEL_FILE == "nanodet-plus-m-1.5x-416.onnx"
    assert BUNDLED_MODEL.parent.name == "models" and BUNDLED_MODEL.name == MODEL_FILE
    assert BUNDLED_MODEL.parent.parent.name == "sentryzero"


def test_person_still_offers_the_model_names():
    # The model file helpers live in model_file (no OpenCV), so the package build can use them.
    from sentryzero import model_file, person
    for name in ("MODEL_URL", "MODEL_FILE", "BUNDLED_MODEL", "MODEL_SHA256", "ModelError",
                 "ensure_model"):
        assert getattr(person, name) is getattr(model_file, name), name


def test_draw_detections_returns_marked_copy():
    f = np.zeros((100, 100, 3), np.uint8)
    out = draw_detections(f, [Detection(10, 10, 60, 60, 0.67)])
    assert f.sum() == 0 and out[10, 30].tolist() != [0, 0, 0]
