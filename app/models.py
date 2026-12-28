"""SQLAlchemy models for SmartClass AI.

Attendance uniqueness is enforced at the database level:
  * one AttendanceSession per (period, date)
  * one AttendanceRecord per (session, student)
"""
from .timeutil import utcnow
from datetime import datetime, time

from flask_login import UserMixin
from werkzeug.security import check_password_hash, generate_password_hash

from .extensions import db

ROLES = ("admin", "hod", "faculty", "coordinator", "student")

ATTENDANCE_STATUSES = ("present", "absent", "late", "od", "permission", "unmarked")
REQUEST_STATUSES = ("pending", "approved", "rejected")
OD_CATEGORIES = (
    "Hackathon", "Sports", "Workshop", "Seminar", "Technical symposium",
    "Cultural event", "College representation", "Internship activity", "Other",
)
PERMISSION_TYPES = (
    "Washroom", "Medical emergency", "Administrative work", "Library",
    "Laboratory work", "Department activity", "Other",
)


class TimestampMixin:
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False)
    updated_at = db.Column(db.DateTime, default=utcnow, onupdate=utcnow, nullable=False)


class Department(TimestampMixin, db.Model):
    __tablename__ = "departments"
    id = db.Column(db.Integer, primary_key=True)
    code = db.Column(db.String(20), unique=True, nullable=False)
    name = db.Column(db.String(120), unique=True, nullable=False)

    def __repr__(self):
        return f"<Department {self.code}>"


class User(UserMixin, TimestampMixin, db.Model):
    __tablename__ = "users"
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(60), unique=True, nullable=False, index=True)
    full_name = db.Column(db.String(120), nullable=False)
    email = db.Column(db.String(120), unique=True)
    role = db.Column(db.String(20), nullable=False, index=True)
    password_hash = db.Column(db.String(255), nullable=False)
    is_active_account = db.Column(db.Boolean, default=True, nullable=False)
    must_change_password = db.Column(db.Boolean, default=False, nullable=False)
    department_id = db.Column(db.Integer, db.ForeignKey("departments.id"))
    department = db.relationship("Department")

    __table_args__ = (db.CheckConstraint(
        "role IN ('admin','hod','faculty','coordinator','student')", name="ck_users_role"),)

    # Flask-Login integrates with is_active; map it to our own flag.
    @property
    def is_active(self):
        return self.is_active_account

    def set_password(self, raw):
        self.password_hash = generate_password_hash(raw)

    def check_password(self, raw):
        return check_password_hash(self.password_hash, raw)

    def has_role(self, *roles):
        return self.role in roles


class Section(TimestampMixin, db.Model):
    __tablename__ = "sections"
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(20), nullable=False)
    department_id = db.Column(db.Integer, db.ForeignKey("departments.id"), nullable=False)
    year = db.Column(db.Integer, nullable=False)
    semester = db.Column(db.Integer, nullable=False)
    coordinator_id = db.Column(db.Integer, db.ForeignKey("faculty.id"))
    department = db.relationship("Department")
    coordinator = db.relationship("Faculty", foreign_keys=[coordinator_id])

    __table_args__ = (db.UniqueConstraint("department_id", "year", "semester", "name",
                                          name="uq_section"),)

    @property
    def label(self):
        return f"{self.department.code} Y{self.year} S{self.semester} {self.name}"


class Faculty(TimestampMixin, db.Model):
    __tablename__ = "faculty"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), unique=True, nullable=False)
    employee_id = db.Column(db.String(30), unique=True, nullable=False)
    designation = db.Column(db.String(80), default="Assistant Professor")
    mobile = db.Column(db.String(20))
    department_id = db.Column(db.Integer, db.ForeignKey("departments.id"), nullable=False)
    user = db.relationship("User", backref=db.backref("faculty_profile", uselist=False))
    department = db.relationship("Department")

    @property
    def name(self):
        return self.user.full_name


class Student(TimestampMixin, db.Model):
    __tablename__ = "students"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), unique=True, nullable=False)
    student_code = db.Column(db.String(30), unique=True, nullable=False)
    roll_number = db.Column(db.String(30), unique=True, nullable=False, index=True)
    section_id = db.Column(db.Integer, db.ForeignKey("sections.id"), nullable=False, index=True)
    mobile = db.Column(db.String(20))
    parent_contact = db.Column(db.String(20))
    photo_filename = db.Column(db.String(255))
    face_consent = db.Column(db.Boolean, default=False, nullable=False)
    enrollment_active = db.Column(db.Boolean, default=True, nullable=False)
    user = db.relationship("User", backref=db.backref("student_profile", uselist=False))
    section = db.relationship("Section", backref="students")

    @property
    def name(self):
        return self.user.full_name

    @property
    def department(self):
        return self.section.department


class Subject(TimestampMixin, db.Model):
    __tablename__ = "subjects"
    id = db.Column(db.Integer, primary_key=True)
    code = db.Column(db.String(20), unique=True, nullable=False)
    name = db.Column(db.String(120), nullable=False)
    department_id = db.Column(db.Integer, db.ForeignKey("departments.id"), nullable=False)
    department = db.relationship("Department")


class Classroom(TimestampMixin, db.Model):
    __tablename__ = "classrooms"
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(60), unique=True, nullable=False)
    capacity = db.Column(db.Integer, default=60, nullable=False)
    is_lab = db.Column(db.Boolean, default=False, nullable=False)


class Period(TimestampMixin, db.Model):
    """A timetable entry: subject taught by a faculty to a section in a room on a weekday."""
    __tablename__ = "periods"
    id = db.Column(db.Integer, primary_key=True)
    day_of_week = db.Column(db.Integer, nullable=False)  # 0 = Monday ... 6 = Sunday
    period_number = db.Column(db.Integer, nullable=False)
    start_time = db.Column(db.Time, nullable=False)
    end_time = db.Column(db.Time, nullable=False)
    section_id = db.Column(db.Integer, db.ForeignKey("sections.id"), nullable=False, index=True)
    subject_id = db.Column(db.Integer, db.ForeignKey("subjects.id"), nullable=False)
    faculty_id = db.Column(db.Integer, db.ForeignKey("faculty.id"), nullable=False, index=True)
    classroom_id = db.Column(db.Integer, db.ForeignKey("classrooms.id"), nullable=False)
    section = db.relationship("Section")
    subject = db.relationship("Subject")
    faculty = db.relationship("Faculty")
    classroom = db.relationship("Classroom")

    __table_args__ = (
        db.CheckConstraint("start_time < end_time", name="ck_period_times"),
        db.CheckConstraint("day_of_week BETWEEN 0 AND 6", name="ck_period_day"),
    )


class Holiday(TimestampMixin, db.Model):
    __tablename__ = "holidays"
    id = db.Column(db.Integer, primary_key=True)
    date = db.Column(db.Date, unique=True, nullable=False)
    name = db.Column(db.String(120), nullable=False)


class AttendanceSession(TimestampMixin, db.Model):
    __tablename__ = "attendance_sessions"
    id = db.Column(db.Integer, primary_key=True)
    period_id = db.Column(db.Integer, db.ForeignKey("periods.id"), nullable=False)
    date = db.Column(db.Date, nullable=False, index=True)
    status = db.Column(db.String(12), nullable=False, default="draft")  # draft | submitted | cancelled
    submitted_by_id = db.Column(db.Integer, db.ForeignKey("faculty.id"))
    submitted_at = db.Column(db.DateTime)
    period = db.relationship("Period", backref="sessions")
    submitted_by = db.relationship("Faculty")
    records = db.relationship("AttendanceRecord", backref="session", cascade="all, delete-orphan")

    __table_args__ = (
        db.UniqueConstraint("period_id", "date", name="uq_session_period_date"),
        db.CheckConstraint("status IN ('draft','submitted','cancelled')", name="ck_session_status"),
    )


class AttendanceRecord(TimestampMixin, db.Model):
    __tablename__ = "attendance_records"
    id = db.Column(db.Integer, primary_key=True)
    session_id = db.Column(db.Integer, db.ForeignKey("attendance_sessions.id"), nullable=False)
    student_id = db.Column(db.Integer, db.ForeignKey("students.id"), nullable=False, index=True)
    status = db.Column(db.String(12), nullable=False, default="unmarked")
    arrival_time = db.Column(db.Time)
    remarks = db.Column(db.String(255))
    # How this status was set: manual | ai | ai_verified | manual_verification
    marked_by = db.Column(db.String(20), nullable=False, default="manual", server_default="manual")
    # Face match score (0-100) when the mark came from recognition; heuristic, not a probability
    confidence = db.Column(db.Float)
    student = db.relationship("Student", backref="attendance_records")

    __table_args__ = (
        db.UniqueConstraint("session_id", "student_id", name="uq_record_session_student"),
        db.CheckConstraint(
            "status IN ('present','absent','late','od','permission','unmarked')",
            name="ck_record_status"),
        db.CheckConstraint(
            "marked_by IN ('manual','ai','ai_verified','manual_verification')",
            name="ck_record_marked_by"),
    )


class AttendanceCorrection(db.Model):
    """Append-only history of every change made to an attendance record."""
    __tablename__ = "attendance_corrections"
    id = db.Column(db.Integer, primary_key=True)
    record_id = db.Column(db.Integer, db.ForeignKey("attendance_records.id"), nullable=False, index=True)
    old_status = db.Column(db.String(12), nullable=False)
    new_status = db.Column(db.String(12), nullable=False)
    reason = db.Column(db.String(255), nullable=False)
    changed_by_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    changed_at = db.Column(db.DateTime, default=utcnow, nullable=False)
    record = db.relationship("AttendanceRecord", backref="corrections")
    changed_by = db.relationship("User")


class ODRequest(TimestampMixin, db.Model):
    __tablename__ = "od_requests"
    id = db.Column(db.Integer, primary_key=True)
    student_id = db.Column(db.Integer, db.ForeignKey("students.id"), nullable=False, index=True)
    category = db.Column(db.String(40), nullable=False)
    event_name = db.Column(db.String(200), nullable=False)
    location = db.Column(db.String(200))
    reason = db.Column(db.Text)
    start_at = db.Column(db.DateTime, nullable=False)
    end_at = db.Column(db.DateTime, nullable=False)
    faculty_coordinator = db.Column(db.String(120))
    document_filename = db.Column(db.String(255))
    status = db.Column(db.String(10), nullable=False, default="pending")
    decided_by_id = db.Column(db.Integer, db.ForeignKey("users.id"))
    decision_remarks = db.Column(db.String(255))
    decided_at = db.Column(db.DateTime)
    student = db.relationship("Student", backref="od_requests")
    decided_by = db.relationship("User")

    __table_args__ = (
        db.CheckConstraint("end_at > start_at", name="ck_od_times"),
        db.CheckConstraint("status IN ('pending','approved','rejected')", name="ck_od_status"),
    )


class PermissionRequest(TimestampMixin, db.Model):
    """Temporary classroom exit. Never changes a student's present status by itself."""
    __tablename__ = "permission_requests"
    id = db.Column(db.Integer, primary_key=True)
    student_id = db.Column(db.Integer, db.ForeignKey("students.id"), nullable=False, index=True)
    period_id = db.Column(db.Integer, db.ForeignKey("periods.id"), nullable=False)
    date = db.Column(db.Date, nullable=False)
    permission_type = db.Column(db.String(40), nullable=False)
    reason = db.Column(db.String(255))
    status = db.Column(db.String(10), nullable=False, default="pending")
    departure_time = db.Column(db.DateTime)
    expected_return = db.Column(db.DateTime)
    return_time = db.Column(db.DateTime)
    decided_by_id = db.Column(db.Integer, db.ForeignKey("faculty.id"))
    student = db.relationship("Student", backref="permission_requests")
    period = db.relationship("Period")
    decided_by = db.relationship("Faculty")

    __table_args__ = (
        db.CheckConstraint("status IN ('pending','approved','rejected')", name="ck_perm_status"),
    )

    @property
    def minutes_outside(self):
        if self.departure_time and self.return_time:
            return int((self.return_time - self.departure_time).total_seconds() // 60)
        return None


class Notification(TimestampMixin, db.Model):
    __tablename__ = "notifications"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    message = db.Column(db.String(500), nullable=False)
    link = db.Column(db.String(255))
    is_read = db.Column(db.Boolean, default=False, nullable=False)
    user = db.relationship("User", backref="notifications")


class AuditLog(db.Model):
    __tablename__ = "audit_logs"
    id = db.Column(db.Integer, primary_key=True)
    actor_id = db.Column(db.Integer, db.ForeignKey("users.id"))
    action = db.Column(db.String(80), nullable=False)
    detail = db.Column(db.String(500))
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False)
    actor = db.relationship("User")


class SystemSetting(db.Model):
    __tablename__ = "system_settings"
    key = db.Column(db.String(60), primary_key=True)
    value = db.Column(db.String(255), nullable=False)


# ---------------------------------------------------------------- face recognition

FACE_STATUSES = ("pending", "registered", "reenroll")
RECOGNITION_STATUSES = ("active", "stopped", "submitted")
VERIFY_ACTIONS = ("present", "absent", "late", "od", "remark", "confirm_ai")


class FaceProfile(TimestampMixin, db.Model):
    """Enrollment record for one existing student. One profile per student (no duplicate students)."""
    __tablename__ = "face_profiles"
    id = db.Column(db.Integer, primary_key=True)
    student_id = db.Column(db.Integer, db.ForeignKey("students.id"), unique=True, nullable=False)
    # Stored flag. The displayed status is computed in face_service.profile_status().
    stored_status = db.Column(db.String(12), nullable=False, default="pending")
    reenroll_reason = db.Column(db.String(255))
    model_name = db.Column(db.String(40), nullable=False, default="dlib-resnet-v1")
    consent_at = db.Column(db.DateTime, nullable=False)
    consent_recorded_by_id = db.Column(db.Integer, db.ForeignKey("users.id"))
    enrolled_at = db.Column(db.DateTime)
    student = db.relationship("Student", backref=db.backref("face_profile", uselist=False))
    embeddings = db.relationship("FaceEmbedding", backref="profile", cascade="all, delete-orphan")

    __table_args__ = (
        db.CheckConstraint("stored_status IN ('pending','registered','reenroll')", name="ck_face_status"),
    )


class FaceEmbedding(db.Model):
    """128-d face embedding (float32 bytes) plus the reference photo it came from."""
    __tablename__ = "face_embeddings"
    id = db.Column(db.Integer, primary_key=True)
    profile_id = db.Column(db.Integer, db.ForeignKey("face_profiles.id"), nullable=False, index=True)
    vector = db.Column(db.LargeBinary, nullable=False)
    quality_score = db.Column(db.Float, nullable=False)
    image_filename = db.Column(db.String(255), nullable=False)
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False)


class RecognitionSession(TimestampMixin, db.Model):
    """Camera recognition for one attendance session (one per period per date)."""
    __tablename__ = "recognition_sessions"
    id = db.Column(db.Integer, primary_key=True)
    attendance_session_id = db.Column(db.Integer, db.ForeignKey("attendance_sessions.id"),
                                      unique=True, nullable=False)
    faculty_id = db.Column(db.Integer, db.ForeignKey("faculty.id"), nullable=False)
    status = db.Column(db.String(12), nullable=False, default="active")
    bridge_token_hash = db.Column(db.String(64))
    started_at = db.Column(db.DateTime, default=utcnow, nullable=False)
    stopped_at = db.Column(db.DateTime)
    frames_processed = db.Column(db.Integer, nullable=False, default=0)
    duplicates_ignored = db.Column(db.Integer, nullable=False, default=0)
    last_face_count = db.Column(db.Integer, nullable=False, default=0)
    last_unknown_count = db.Column(db.Integer, nullable=False, default=0)
    last_frame_at = db.Column(db.DateTime)
    last_flags = db.Column(db.String(255))  # e.g. "blurry:2,small:1"
    attendance_session = db.relationship("AttendanceSession", backref=db.backref("recognition", uselist=False))
    faculty = db.relationship("Faculty")

    __table_args__ = (
        db.CheckConstraint("status IN ('active','stopped','submitted')", name="ck_recog_status"),
    )


class RecognitionResult(db.Model):
    """Stored only for events a faculty member must see: a confident match, a suggestion needing
    verification, or several possible matches. Transient per-frame problems (blur, small face,
    unknown) are counted on RecognitionSession, not stored, to keep the table bounded."""
    __tablename__ = "recognition_results"
    id = db.Column(db.Integer, primary_key=True)
    recognition_session_id = db.Column(db.Integer, db.ForeignKey("recognition_sessions.id"),
                                       nullable=False, index=True)
    category = db.Column(db.String(12), nullable=False)  # auto | suggest | multiple
    student_id = db.Column(db.Integer, db.ForeignKey("students.id"), index=True)
    candidate_ids = db.Column(db.String(255))  # comma-separated, for multiple
    distance = db.Column(db.Float)
    score = db.Column(db.Float)
    bbox = db.Column(db.String(120))
    frame_no = db.Column(db.Integer, nullable=False, default=0)
    resolved = db.Column(db.Boolean, nullable=False, default=False)
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False)
    student = db.relationship("Student")
    recognition = db.relationship("RecognitionSession", backref="results")

    __table_args__ = (
        db.CheckConstraint("category IN ('auto','suggest','multiple')", name="ck_result_category"),
    )


class ManualVerification(db.Model):
    """Every faculty decision taken on the camera review screen (append-only)."""
    __tablename__ = "manual_verifications"
    id = db.Column(db.Integer, primary_key=True)
    attendance_record_id = db.Column(db.Integer, db.ForeignKey("attendance_records.id"),
                                     nullable=False, index=True)
    recognition_session_id = db.Column(db.Integer, db.ForeignKey("recognition_sessions.id"))
    action = db.Column(db.String(12), nullable=False)
    previous_status = db.Column(db.String(12), nullable=False)
    new_status = db.Column(db.String(12), nullable=False)
    remarks = db.Column(db.String(255))
    verified_by_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False)
    record = db.relationship("AttendanceRecord", backref="verifications")
    verified_by = db.relationship("User")

    __table_args__ = (
        db.CheckConstraint("action IN ('present','absent','late','od','remark','confirm_ai')",
                           name="ck_verify_action"),
    )

