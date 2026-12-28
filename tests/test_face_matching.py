"""Matching rules, thresholds and image checks. Pure logic plus real OpenCV image processing."""
import numpy as np
import pytest

from app.services import face_engine as engine
from app.services import face_service as fs
from app.services.settings_service import set_setting

AUTO, VERIFY, MARGIN = 0.45, 0.55, 0.04


def test_clear_match_is_auto():
    assert fs.classify_match({1: 0.30, 2: 0.90}, AUTO, VERIFY, MARGIN) == ("auto", 1, [1], 0.30)


def test_borderline_match_needs_verification():
    category, sid, _, d = fs.classify_match({1: 0.50, 2: 0.90}, AUTO, VERIFY, MARGIN)
    assert (category, sid, d) == ("suggest", 1, 0.50)


def test_no_close_student_is_unknown():
    assert fs.classify_match({1: 0.80, 2: 0.95}, AUTO, VERIFY, MARGIN)[0] == "unknown"


def test_no_enrolled_students_is_unknown():
    assert fs.classify_match({}, AUTO, VERIFY, MARGIN)[0] == "unknown"


def test_two_similar_students_are_ambiguous():
    category, sid, candidates, _ = fs.classify_match({1: 0.30, 2: 0.32}, AUTO, VERIFY, MARGIN)
    assert category == "multiple" and sid is None and set(candidates) == {1, 2}


def test_far_second_student_does_not_make_it_ambiguous():
    assert fs.classify_match({1: 0.30, 2: 0.50}, AUTO, VERIFY, MARGIN)[0] == "auto"


def test_score_is_bounded_and_monotonic():
    assert fs.score_from_distance(0.0) == 100.0
    assert fs.score_from_distance(0.6) == 0.0
    assert fs.score_from_distance(9.9) == 0.0
    assert fs.score_from_distance(0.2) > fs.score_from_distance(0.4)
    assert fs.score_from_distance(None) == 0.0


def test_thresholds_are_configurable(app):
    set_setting("ai_auto_distance", "0.20")
    from app.extensions import db
    db.session.commit()
    t = fs.thresholds()
    assert t["auto"] == 0.20
    # With the stricter threshold the same distance is now only a suggestion
    assert fs.classify_match({1: 0.30}, t["auto"], t["verify"], t["margin"])[0] == "suggest"


def test_blur_score_separates_sharp_from_blurred():
    cv2 = pytest.importorskip("cv2")
    rng = np.random.default_rng(0)
    sharp = rng.integers(0, 255, (200, 200, 3), dtype=np.uint8)
    blurred = cv2.GaussianBlur(sharp, (31, 31), 0)
    box = [0, 200, 200, 0]
    assert engine.blur_score(sharp, box) > 40
    assert engine.blur_score(blurred, box) < 40


def test_brightness_detects_low_light():
    pytest.importorskip("cv2")
    bright = np.full((120, 160, 3), 150, dtype=np.uint8)
    dark = np.full((120, 160, 3), 10, dtype=np.uint8)
    assert engine.brightness(bright) > 45 > engine.brightness(dark)


def test_decode_rejects_non_images():
    pytest.importorskip("cv2")
    with pytest.raises(ValueError):
        engine.decode_image(b"not an image at all")


def test_decode_scales_large_photos():
    cv2 = pytest.importorskip("cv2")
    big = np.zeros((600, 2000, 3), dtype=np.uint8)
    ok, buf = cv2.imencode(".jpg", big)
    rgb = engine.decode_image(buf.tobytes())
    assert rgb.shape[1] == engine.MAX_WIDTH


# ---------------------------------------------------------------- real dlib models (if installed)

def test_real_engine_loads_and_finds_no_face_in_blank_image():
    ready, message = engine.status()
    if not ready:
        pytest.skip(message)
    blank = np.zeros((240, 320, 3), dtype=np.uint8)
    assert engine.detect(blank) == []
    assert "ready" in message.lower()


def test_real_enrollment_rejects_photo_without_face(app, ids):
    ready, message = engine.status()
    if not ready:
        pytest.skip(message)
    cv2 = pytest.importorskip("cv2")
    from app.models import User
    from app.services import face_service
    blank = np.full((240, 320, 3), 128, dtype=np.uint8)
    ok, buf = cv2.imencode(".jpg", blank)
    admin = User.query.filter_by(role="admin").one()
    report = face_service.enroll(ids.students[0], [("blank.jpg", buf.tobytes())], admin, consent=True)
    assert report["status"] == "pending" and report["accepted"] == 0
    assert "No face found" in report["problems"][0]["problem"]


def test_enrollment_requires_consent(app, ids):
    from app.models import User
    from app.services import face_service
    admin = User.query.filter_by(role="admin").one()
    with pytest.raises(face_service.FaceError, match="consent"):
        face_service.enroll(ids.students[0], [("x.jpg", b"x")], admin, consent=False)
