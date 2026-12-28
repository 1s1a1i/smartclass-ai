import os
import time
import uuid
from collections import defaultdict, deque
from functools import wraps

from flask import abort, current_app, flash, redirect, request, url_for
from flask_login import current_user
from werkzeug.utils import secure_filename


def roles_required(*roles):
    """Allow only the listed roles. Unauthenticated users are sent to login; others get 403."""
    def decorator(view):
        @wraps(view)
        def wrapper(*args, **kwargs):
            if not current_user.is_authenticated:
                return current_app.login_manager.unauthorized()
            if current_user.role not in roles:
                abort(403)
            if current_user.must_change_password and request.endpoint != "auth.change_password":
                flash("Please change your temporary password before continuing.", "warning")
                return redirect(url_for("auth.change_password"))
            return view(*args, **kwargs)
        return wrapper
    return decorator


class LoginRateLimiter:
    """Sliding-window limiter keyed by username and client address (in-memory, single process)."""

    def __init__(self):
        self._attempts = defaultdict(deque)

    def _prune(self, key, window):
        q = self._attempts[key]
        now = time.time()
        while q and now - q[0] > window:
            q.popleft()
        return q

    def is_blocked(self, key, limit, window):
        return len(self._prune(key, window)) >= limit

    def record_failure(self, key, window):
        self._prune(key, window).append(time.time())

    def reset(self, key):
        self._attempts.pop(key, None)


login_limiter = LoginRateLimiter()


def save_upload(file_storage, subfolder):
    """Validate extension and store with a random name. Returns the stored filename or None."""
    if not file_storage or not file_storage.filename:
        return None
    name = secure_filename(file_storage.filename)
    ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    allowed = current_app.config["ALLOWED_PHOTO_EXTENSIONS"] | {"pdf"}
    if ext not in allowed:
        raise ValueError("Unsupported file type. Upload PNG, JPG or PDF files.")
    folder = os.path.join(current_app.config["UPLOAD_FOLDER"], subfolder)
    os.makedirs(folder, exist_ok=True)
    stored = f"{uuid.uuid4().hex}.{ext}"
    file_storage.save(os.path.join(folder, stored))
    return f"{subfolder}/{stored}"
