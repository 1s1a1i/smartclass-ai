def register_blueprints(app):
    from .api import bp as api_bp
    from .camera import bp as camera_bp
    from .face import bp as face_bp
    from .admin import bp as admin_bp
    from .auth import bp as auth_bp
    from .coordinator import bp as coordinator_bp
    from .faculty import bp as faculty_bp
    from .hod import bp as hod_bp
    from .main import bp as main_bp
    from .reports import bp as reports_bp
    from .student import bp as student_bp

    for blueprint in (auth_bp, admin_bp, hod_bp, faculty_bp, coordinator_bp, student_bp,
                      reports_bp, api_bp, camera_bp, face_bp, main_bp):
        app.register_blueprint(blueprint)
