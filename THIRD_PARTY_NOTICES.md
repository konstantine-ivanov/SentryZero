# Third-party notices

SentryZero itself is MIT-licensed (see `LICENSE`). It uses the following third-party work.

## NanoDet-Plus person/object detection model

- **What:** `object_detection_nanodet_2022nov.onnx` (NanoDet-Plus-m-1.5x, 416×416 input, COCO classes).
  SentryZero downloads it on first use, or ships it inside the device package.
- **License:** Apache License 2.0
- **Model source:** OpenCV Zoo, https://github.com/opencv/opencv_zoo/tree/main/models/object_detection_nanodet
- **Original project:** NanoDet by RangiLyu, https://github.com/RangiLyu/nanodet
- **Note:** SentryZero's decoding code (`src/sentryzero/person.py`) was written independently for this project. No OpenCV Zoo code is included.

## OpenCV (opencv-python-headless)

- **What:** the `opencv-python-headless` Python package. The CardputerZero Store package bundles it, so installing SentryZero doesn't pull in the system's much larger OpenCV. It contains further libraries (for example FFmpeg, OpenBLAS and libpng), each under its own licence, as listed in its third-party licence file.
- **License:** Apache License 2.0 (OpenCV); the bundled libraries keep their own licences.
- **Source:** https://github.com/opencv/opencv-python
- **In the Store package:** its licence files are installed in `/usr/share/doc/sentryzero/opencv-python-headless/`.

A copy of the Apache License 2.0 is available at https://www.apache.org/licenses/LICENSE-2.0.
