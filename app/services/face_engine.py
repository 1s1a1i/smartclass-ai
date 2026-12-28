"""Low-level face detection and embedding.

Uses dlib's pretrained models through the `face_recognition` package:
  * HOG face detector (CPU, runs locally)
  * ResNet face-embedding model (128 numbers per face)

These packages are OPTIONAL. If they are missing, `status()` reports why and the rest of the
application (including manual attendance) keeps working. Nothing is sent to a cloud service.
"""
from dataclasses import dataclass

import numpy as np

MODEL_NAME = "dlib-resnet-v1"
MAX_WIDTH = 960  # larger photos are scaled down before processing


@dataclass
class Observation:
    top: int
    right: int
    bottom: int
    left: int
    encoding: np.ndarray
    blur: float  # variance of the Laplacian inside the face box; low = blurry

    @property
    def width(self):
        return self.right - self.left

    @property
    def box(self):
        return [self.top, self.right, self.bottom, self.left]


_fr = None
_cv2 = None


def _load():
    global _fr, _cv2
    if _fr is None:
        import cv2  # noqa: WPS433 (optional import, loaded on demand)
        import face_recognition  # noqa: WPS433
        _cv2, _fr = cv2, face_recognition
    return _fr, _cv2


def status():
    """(ready, message). Never raises."""
    try:
        _load()
        return True, "Face recognition engine ready (local dlib models)."
    except Exception as exc:  # ImportError or a broken native library
        return False, f"Face recognition is not installed: {exc}"


def decode_image(data: bytes) -> np.ndarray:
    """Decode JPEG/PNG bytes to an RGB uint8 array, scaled to at most MAX_WIDTH wide."""
    _, cv2 = _load()
    buf = np.frombuffer(data, dtype=np.uint8)
    bgr = cv2.imdecode(buf, cv2.IMREAD_COLOR)
    if bgr is None:
        raise ValueError("The image could not be read. Use a JPEG or PNG file.")
    h, w = bgr.shape[:2]
    if w > MAX_WIDTH:
        scale = MAX_WIDTH / w
        bgr = cv2.resize(bgr, (MAX_WIDTH, int(h * scale)), interpolation=cv2.INTER_AREA)
    return cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)


def brightness(rgb: np.ndarray) -> float:
    """Mean grey level 0-255. Used to detect low-light frames."""
    _, cv2 = _load()
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    return float(gray.mean())


def blur_score(rgb: np.ndarray, box) -> float:
    """Variance of the Laplacian over the face region. Sharp faces score high, blurred ones low."""
    _, cv2 = _load()
    top, right, bottom, left = box
    crop = rgb[max(top, 0):max(bottom, 0), max(left, 0):max(right, 0)]
    if crop.size == 0:
        return 0.0
    gray = cv2.cvtColor(crop, cv2.COLOR_RGB2GRAY)
    return float(cv2.Laplacian(gray, cv2.CV_64F).var())


def detect(rgb: np.ndarray, upsample: int = 1) -> list:
    """Find every face in the image and compute its embedding. Returns a list of Observation."""
    fr, _ = _load()
    locations = fr.face_locations(rgb, number_of_times_to_upsample=upsample, model="hog")
    if not locations:
        return []
    encodings = fr.face_encodings(rgb, known_face_locations=locations, num_jitters=1)
    observations = []
    for loc, enc in zip(locations, encodings):
        top, right, bottom, left = loc
        observations.append(Observation(top, right, bottom, left, np.asarray(enc, dtype=np.float64),
                                        blur_score(rgb, loc)))
    return observations


def distances(known: np.ndarray, encoding: np.ndarray) -> np.ndarray:
    """Euclidean distance from one encoding to each row of `known`. Lower = more similar."""
    if known.size == 0:
        return np.array([])
    return np.linalg.norm(known - encoding, axis=1)
