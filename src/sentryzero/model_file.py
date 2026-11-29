"""The person detection model file: its name, checksum and where it comes from.

No OpenCV here, so the package build can use it on a system without OpenCV. sentryzero.person
offers the same names.
"""

from __future__ import annotations

import hashlib
import os
import urllib.request
from pathlib import Path
from typing import Callable

MODEL_URL = ("https://media.githubusercontent.com/media/opencv/opencv_zoo/main/models/"
             "object_detection_nanodet/object_detection_nanodet_2022nov.onnx")
MODEL_FILE = "nanodet-plus-m-1.5x-416.onnx"
# In the .deb the model ships here; in a checkout this file does not exist.
BUNDLED_MODEL = Path(__file__).resolve().parent / "models" / MODEL_FILE
MODEL_SHA256 = "4b82da9944b88577175ee23a459dce2e26e6e4be573def65b1055dc2d9720186"


class ModelError(RuntimeError):
    """The model file couldn't be downloaded or doesn't match its checksum."""


def _download(url: str, dest: Path) -> None:
    with urllib.request.urlopen(url, timeout=60) as response, open(dest, "wb") as out:
        while chunk := response.read(1 << 16):
            out.write(chunk)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1 << 16):
            digest.update(chunk)
    return digest.hexdigest()


def ensure_model(path: Path, url: str = MODEL_URL, sha256: str = MODEL_SHA256,
                 download: Callable[[str, Path], None] = _download,
                 bundled: Path = BUNDLED_MODEL) -> Path:
    """Return a model file with the right checksum: `path`, else the one shipped in the package,
    else download it to `path`."""
    path = Path(path)
    if path.exists() and _sha256(path) == sha256:
        return path
    bundled = Path(bundled)
    if bundled.is_file() and _sha256(bundled) == sha256:
        return bundled
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_name(path.name + ".part")
    try:
        download(url, part)
    except Exception as exc:
        part.unlink(missing_ok=True)
        raise ModelError(f"Couldn't download the person detection model from {url}: {exc}") from exc
    if _sha256(part) != sha256:
        part.unlink(missing_ok=True)
        raise ModelError(f"Downloaded model from {url} has the wrong checksum; not using it.")
    os.replace(part, path)
    return path
