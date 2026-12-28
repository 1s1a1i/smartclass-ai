from flask import current_app

from ..extensions import db
from ..models import SystemSetting

DEFAULTS = {
    "grace_minutes": lambda: str(current_app.config["DEFAULT_GRACE_MINUTES"]),
    "min_attendance": lambda: str(current_app.config["DEFAULT_MIN_ATTENDANCE"]),
    # Credit policies: 1 = counts as attended, 0 = counts as not attended
    "late_credit": lambda: "1",
    "od_credit": lambda: "1",
    "permission_credit": lambda: "1",
    # Days after a session date during which faculty may still correct it
    "correction_window_days": lambda: "7",
    # Face recognition thresholds. Distances are Euclidean between 128-d embeddings (lower = closer).
    # Defaults follow the widely used dlib guidance (~0.6 same person). They MUST be calibrated
    # with consented demonstration data before use; see docs/FACE_RECOGNITION.md.
    "ai_auto_distance": lambda: "0.45",     # at or below: reliable match, added to draft
    "ai_verify_distance": lambda: "0.55",   # between auto and this: suggestion needing verification
    "ai_margin": lambda: "0.04",            # two different students closer than this together = ambiguous
    "ai_min_face_px": lambda: "60",         # faces narrower than this are too far/small to match
    "ai_blur_threshold": lambda: "40",      # Laplacian variance below this = blurry
    "ai_min_brightness": lambda: "45",      # mean grey level below this = low light
    "ai_min_enroll_images": lambda: "3",    # clear, single-face photos needed to register
    "ai_reenroll_days": lambda: "365",      # registrations older than this need re-enrollment
}


def get_setting(key):
    row = db.session.get(SystemSetting, key)
    if row:
        return row.value
    return DEFAULTS[key]()


def get_float(key):
    return float(get_setting(key))


def get_int(key):
    return int(float(get_setting(key)))


def set_setting(key, value):
    if key not in DEFAULTS:
        raise ValueError(f"Unknown setting: {key}")
    row = db.session.get(SystemSetting, key)
    if row is None:
        row = SystemSetting(key=key, value=str(value))
        db.session.add(row)
    else:
        row.value = str(value)
