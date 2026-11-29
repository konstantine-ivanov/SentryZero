"""Integration tests with the real NanoDet model. Downloads ~4 MB once into ~/.cache/sentryzero-test.

The test photos come from the MobileNet-SSD repo's sample images (PASCAL VOC). They are
downloaded at test time and never committed.
"""

import hashlib
import urllib.request
from pathlib import Path

import cv2
import numpy as np
import pytest

from sentryzero.person import NanoDetPersonDetector, ensure_model

pytestmark = pytest.mark.model

CACHE = Path.home() / ".cache" / "sentryzero-test"
IMAGES = {
    "000001.jpg": "3f0bdad67d01aa452929683b74a124a2926b6bce534c85f3ee0f00e20eeacab0",
    "004545.jpg": "ed22f6b4c8c33e50e391e089ede14e8fa9402c623b09dbcf010e804770698fbb",
}
IMAGE_URL = "https://raw.githubusercontent.com/chuanqi305/MobileNet-SSD/master/images/{}"


def _fetch_image(name: str, sha256: str) -> Path:
    path = CACHE / name
    if not path.exists() or hashlib.sha256(path.read_bytes()).hexdigest() != sha256:
        CACHE.mkdir(parents=True, exist_ok=True)
        urllib.request.urlretrieve(IMAGE_URL.format(name), path)
    if hashlib.sha256(path.read_bytes()).hexdigest() != sha256:
        raise RuntimeError(f"{name}: checksum mismatch")
    return path


@pytest.fixture(scope="session")
def detector():
    try:
        model = ensure_model(CACHE / "nanodet.onnx")
    except Exception as exc:  # offline, blocked, ...
        pytest.skip(f"model download failed: {exc}")
    return NanoDetPersonDetector(model, confidence=0.5)


@pytest.fixture(scope="session")
def images():
    try:
        return {name: _fetch_image(name, sha) for name, sha in IMAGES.items()}
    except Exception as exc:
        pytest.skip(f"test image download failed: {exc}")


def iou(a, b):
    ix = max(0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = ix * iy
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union


def test_finds_person_000001(detector, images):
    [d] = detector.detect(cv2.imread(str(images["000001.jpg"])))
    assert d.confidence >= 0.6
    assert iou((d.x1, d.y1, d.x2, d.y2), (35, 16, 347, 428)) >= 0.8


def test_finds_two_people_004545(detector, images):
    assert len(detector.detect(cv2.imread(str(images["004545.jpg"])))) == 2


def test_black_frame_has_no_people(detector):
    assert detector.detect(np.zeros((720, 1280, 3), np.uint8)) == []
