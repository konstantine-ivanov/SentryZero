"""Person detection with the NanoDet-Plus model (ONNX, Apache-2.0, from OpenCV Zoo).

The decoding below is our own implementation. It works on OpenCV 4.10 (the CardputerZero's
OS) and OpenCV 5.x: the model's output order differs between those versions, so outputs are
matched by shape, never by position.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Protocol, Sequence

import cv2
import numpy as np

# The model file's name, checksum and download live in model_file (no OpenCV); offered here too.
from sentryzero.model_file import (  # noqa: F401
    BUNDLED_MODEL, MODEL_FILE, MODEL_SHA256, MODEL_URL, ModelError, ensure_model)

INPUT_SIZE = 416
COCO_PERSON = 0

_REG_MAX = 7                      # each box side is predicted as a distribution over 8 bins
_REG_BINS = _REG_MAX + 1
_MEAN = np.array([103.53, 116.28, 123.675], np.float32)  # BGR
_STD = np.array([57.375, 57.12, 58.395], np.float32)


@dataclass(frozen=True)
class Detection:
    x1: int
    y1: int
    x2: int
    y2: int
    confidence: float


class PersonDetector(Protocol):
    def detect(self, frame_bgr: np.ndarray) -> list[Detection]: ...


def letterbox(frame: np.ndarray, size: int = INPUT_SIZE) -> tuple[np.ndarray, float, int, int]:
    """Fit `frame` into a size x size black square without stretching.

    Returns (square image, scale, left padding, top padding).
    """
    h, w = frame.shape[:2]
    scale = min(size / w, size / h)
    new_w, new_h = round(w * scale), round(h * scale)
    left, top = (size - new_w) // 2, (size - new_h) // 2
    canvas = np.zeros((size, size, 3), np.uint8)
    canvas[top:top + new_h, left:left + new_w] = cv2.resize(frame, (new_w, new_h))
    return canvas, scale, left, top


def decode_nanodet(outputs: Sequence[np.ndarray], size: int = INPUT_SIZE, conf: float = 0.35,
                   iou: float = 0.6) -> list[tuple[tuple[float, float, float, float], float, int]]:
    """Turn raw NanoDet outputs into (box x1,y1,x2,y2 in input pixels, confidence, class id)."""
    reg_by_rows = {o.shape[-2]: o for o in outputs if o.shape[-1] == 4 * _REG_BINS}
    cls_by_rows = {o.shape[-2]: o for o in outputs if o.shape[-1] != 4 * _REG_BINS}

    all_boxes, all_scores = [], []
    for rows, cls in cls_by_rows.items():
        reg = reg_by_rows[rows]
        width = int(round(np.sqrt(rows)))           # cells per row at this level
        stride = size / width                        # 8, 16 or 32 pixels per cell
        idx = np.arange(rows)
        cx = (idx % width) * stride + 0.5 * (stride - 1)
        cy = (idx // width) * stride + 0.5 * (stride - 1)

        logits = reg.reshape(rows, 4, _REG_BINS)
        probs = np.exp(logits - logits.max(axis=2, keepdims=True))
        probs /= probs.sum(axis=2, keepdims=True)
        dist = (probs @ np.arange(_REG_BINS, dtype=np.float32)) * stride  # left, top, right, bottom

        boxes = np.column_stack([cx - dist[:, 0], cy - dist[:, 1], cx + dist[:, 2], cy + dist[:, 3]])
        all_boxes.append(np.clip(boxes, 0, size))
        all_scores.append(cls.reshape(rows, -1))

    if not all_boxes:
        return []
    boxes = np.concatenate(all_boxes)
    scores = np.concatenate(all_scores)
    class_ids = scores.argmax(axis=1)
    confidences = scores.max(axis=1)

    candidates = np.flatnonzero(confidences >= conf)
    if candidates.size == 0:
        return []
    xywh = boxes[candidates].copy()
    xywh[:, 2:] -= xywh[:, :2]
    keep = np.array(cv2.dnn.NMSBoxes(xywh.tolist(), confidences[candidates].tolist(), conf, iou)).reshape(-1)
    result = []
    for k in candidates[keep]:
        x1, y1, x2, y2 = (float(v) for v in boxes[k])
        result.append(((x1, y1, x2, y2), float(confidences[k]), int(class_ids[k])))
    return result


class NanoDetPersonDetector:
    """Finds people in a BGR frame. `net` lets tests inject a fake network."""

    def __init__(self, model_path: Path | None, confidence: float = 0.5, net=None):
        if net is None:
            if model_path is None:
                raise ValueError("model_path is required when no net is given")
            net = cv2.dnn.readNet(str(model_path))
        self.net = net
        self.confidence = confidence

    def detect(self, frame_bgr: np.ndarray) -> list[Detection]:
        h, w = frame_bgr.shape[:2]
        square, scale, left, top = letterbox(frame_bgr)
        blob = cv2.dnn.blobFromImage((square.astype(np.float32) - _MEAN) / _STD)
        self.net.setInput(blob)
        outputs = self.net.forward(self.net.getUnconnectedOutLayersNames())

        people = []
        for (x1, y1, x2, y2), confidence, class_id in decode_nanodet(outputs, conf=self.confidence):
            if class_id != COCO_PERSON:
                continue
            people.append(Detection(
                x1=_to_frame(x1, left, scale, w), y1=_to_frame(y1, top, scale, h),
                x2=_to_frame(x2, left, scale, w), y2=_to_frame(y2, top, scale, h),
                confidence=confidence,
            ))
        return people


def _to_frame(value: float, offset: int, scale: float, limit: int) -> int:
    return min(max(round((value - offset) / scale), 0), limit - 1)


def draw_detections(frame_bgr: np.ndarray, detections: list[Detection]) -> np.ndarray:
    """Return a copy of the frame with a green box and "person NN%" label per detection."""
    out = frame_bgr.copy()
    green = (0, 200, 0)
    for d in detections:
        cv2.rectangle(out, (d.x1, d.y1), (d.x2, d.y2), green, 2)
        label = f"person {round(d.confidence * 100)}%"
        (tw, th), baseline = cv2.getTextSize(label, cv2.FONT_HERSHEY_SIMPLEX, 0.5, 1)
        label_top = max(d.y1 - th - baseline - 4, 0)
        cv2.rectangle(out, (d.x1, label_top), (d.x1 + tw + 4, label_top + th + baseline + 4), green, -1)
        cv2.putText(out, label, (d.x1 + 2, label_top + th + 2), cv2.FONT_HERSHEY_SIMPLEX, 0.5,
                    (0, 0, 0), 1, cv2.LINE_AA)
    return out


def to_jpeg(frame_bgr: np.ndarray, quality: int = 85) -> bytes:
    ok, buf = cv2.imencode(".jpg", frame_bgr, [cv2.IMWRITE_JPEG_QUALITY, quality])
    if not ok:
        raise ValueError("Couldn't encode the frame as JPEG")
    return buf.tobytes()
