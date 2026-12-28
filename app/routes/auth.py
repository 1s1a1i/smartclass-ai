from flask import Blueprint, current_app, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required, login_user, logout_user

from ..extensions import db
from ..models import AuditLog, User
from ..security import login_limiter
from .main import ROLE_HOME

bp = Blueprint("auth", __name__, url_prefix="/auth")


@bp.route("/login", methods=["GET", "POST"])
def login():
    if current_user.is_authenticated:
        return redirect(url_for(ROLE_HOME[current_user.role]))
    if request.method == "POST":
        username = (request.form.get("username") or "").strip().lower()
        password = request.form.get("password") or ""
        client = request.remote_addr or "unknown"
        cfg = current_app.config
        keys = [f"user:{username}", f"ip:{client}"]
        window, limit = cfg["LOGIN_WINDOW_SECONDS"], cfg["LOGIN_MAX_ATTEMPTS"]
        if any(login_limiter.is_blocked(k, limit, window) for k in keys):
            flash("Too many failed attempts. Please wait 15 minutes and try again.", "danger")
            return render_template("auth/login.html", username=username), 429

        user = User.query.filter_by(username=username).first()
        if user is None or not user.check_password(password):
            for k in keys:
                login_limiter.record_failure(k, window)
            flash("Invalid username or password.", "danger")
            return render_template("auth/login.html", username=username), 401
        if not user.is_active_account:
            flash("This account is deactivated. Contact the administrator.", "danger")
            return render_template("auth/login.html", username=username), 403

        for k in keys:
            login_limiter.reset(k)
        login_user(user, remember=False)
        db.session.add(AuditLog(actor_id=user.id, action="auth.login", detail=client))
        db.session.commit()
        if user.must_change_password:
            flash("Please set a new password to continue.", "warning")
            return redirect(url_for("auth.change_password"))
        return redirect(request.args.get("next") or url_for(ROLE_HOME[user.role]))
    return render_template("auth/login.html", username="")


@bp.route("/logout", methods=["POST"])
@login_required
def logout():
    logout_user()
    flash("You have been logged out.", "info")
    return redirect(url_for("auth.login"))


@bp.route("/change-password", methods=["GET", "POST"])
@login_required
def change_password():
    if request.method == "POST":
        current_pw = request.form.get("current_password") or ""
        new_pw = request.form.get("new_password") or ""
        confirm = request.form.get("confirm_password") or ""
        if not current_user.check_password(current_pw):
            flash("Current password is incorrect.", "danger")
        elif len(new_pw) < 8:
            flash("New password must be at least 8 characters.", "danger")
        elif new_pw != confirm:
            flash("The new passwords do not match.", "danger")
        elif new_pw == current_pw:
            flash("Choose a password different from the current one.", "danger")
        else:
            current_user.set_password(new_pw)
            current_user.must_change_password = False
            db.session.add(AuditLog(actor_id=current_user.id, action="auth.change_password"))
            db.session.commit()
            flash("Password updated successfully.", "success")
            return redirect(url_for(ROLE_HOME[current_user.role]))
    return render_template("auth/change_password.html")
