from flask import Blueprint, flash, redirect, render_template, url_for
from flask_login import current_user, login_required

from ..extensions import db
from ..models import Notification

bp = Blueprint("main", __name__)

ROLE_HOME = {
    "admin": "admin.dashboard",
    "hod": "hod.dashboard",
    "faculty": "faculty.dashboard",
    "coordinator": "coordinator.dashboard",
    "student": "student.dashboard",
}


@bp.route("/")
@login_required
def index():
    return redirect(url_for(ROLE_HOME[current_user.role]))


@bp.route("/notifications")
@login_required
def notifications():
    items = (Notification.query.filter_by(user_id=current_user.id)
             .order_by(Notification.created_at.desc()).limit(100).all())
    return render_template("notifications.html", items=items)


@bp.route("/notifications/mark-all-read", methods=["POST"])
@login_required
def mark_all_read():
    Notification.query.filter_by(user_id=current_user.id, is_read=False).update({"is_read": True})
    db.session.commit()
    flash("All notifications marked as read.", "success")
    return redirect(url_for("main.notifications"))


@bp.route("/sw.js")
def service_worker():
    """Served from the root so the worker can control the whole site."""
    from flask import current_app, send_from_directory
    response = send_from_directory(current_app.static_folder, "sw.js", mimetype="application/javascript")
    response.headers["Service-Worker-Allowed"] = "/"
    response.headers["Cache-Control"] = "no-cache"
    return response
