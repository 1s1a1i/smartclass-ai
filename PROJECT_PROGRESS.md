# SmartClass AI — project progress

Last verified: 27 Dec 2026 (automated tests, a live server against PostgreSQL 16, and an end-to-end
HTTP run with CSRF enabled).

## Verification performed

| Check | Result |
|---|---|
| `pytest -q` (SQLite in-memory) | **74 passed** |
| Page smoke test across admin, faculty, student, HOD roles, including cross-role 403s (SQLite) | 36/36 |
| Same smoke test on PostgreSQL 16 | 36/36 |
| End-to-end over HTTP with gunicorn + PostgreSQL, CSRF on: login errors, faculty correction with reason, student restrictions, error pages | 13/13 |
| `flask db upgrade` on empty SQLite and PostgreSQL | OK |
| `python -m scripts.seed_demo` on both | OK |

These are the only verifications run. Windows PowerShell commands were **not** executed on Windows in this
environment; they follow the standard commands but should be confirmed on a Windows machine.

## Completed

- **Foundation:** application factory, environment config (`.env` loaded), SQLAlchemy models with DB-level
  uniqueness and check constraints, Alembic migrations, role-based access on every route, CSRF protection,
  login rate limiting, password hashing, forced password change, admin password reset, account activation.
- **Administration:** departments, sections (with coordinator), subjects, classrooms, holidays, policy
  settings, faculty and HOD accounts, student management (add, search, filter, photo upload, enrollment and
  consent flags), Excel import with template, validation, preview and all-or-nothing commit, audit history.
- **Timetable:** periods by weekday, section and faculty views, conflict detection (faculty, section, room,
  invalid or overlapping times, duplicate period numbers), current and upcoming class detection, deletion
  blocked for periods that already have attendance.
- **Attendance:** sessions created on demand (one per period and date, idempotent), unmarked default, draft
  autosave with server confirmation, local draft backup and restore, submit only when every student is marked,
  read-only after submission, corrections with a required reason and append-only history, correction window,
  viewing of past sessions, quick actions (mark all present or absent, reset, search, status filter).
- **Late arrivals:** arrival time captured, grace period configurable, late suggestion shown for faculty to
  confirm.
- **Permissions:** request by student or created by faculty, approve or reject with an expected return,
  departure and return recording, minutes outside, overdue indicator, never converting present to absent.
- **OD:** categories, date and time window, event details, optional supporting document (type- and
  size-checked, served only to authorised users), overlap prevention, HOD approve or reject with remarks,
  notifications, approved OD converting absences into credit.
- **Calculation engine:** centralised in `attendance_service.py`; configurable late, OD and permission
  credits; unsubmitted and cancelled sessions excluded; target calculator (consecutive classes needed).
- **Dashboards:** admin (counts and Chart.js trends, department comparison), HOD (low attendance,
  unsubmitted classes, pending OD), faculty (today, current class, pending permissions), coordinator (section
  overview, frequently absent students, shortage notifications), student (overall and subject-wise
  attendance, weekly trend, target calculator, timetable, upcoming classes, shortage alert).
- **Reports:** attendance report in Excel, CSV (UTF-8 with BOM for Excel) and PDF, with filters and role-scoped
  data; header includes college name, title, generation time and totals.
- **Frontend:** Bootstrap 5, dark and light themes, responsive layout, mobile bottom navigation for faculty,
  toasts, confirmations, empty states, accessible labels on controls.
- **PWA:** manifest, root-scoped service worker that caches only the application shell, local draft backup.
- **Deployment:** Dockerfile (gunicorn, non-root user, migrations on start), docker-compose with PostgreSQL,
  render.yaml, Windows setup script.
- **Demo data:** fictional college data, conflict-free timetable, 150 students, 15 faculty, 5 HODs, three weeks
  of history, sample OD and permission requests, notifications.

## Pending (not in this release)

Ordered by priority for the next iteration.

1. **Face-recognition attendance: implemented, not calibrated.** Consent-based enrollment, camera sessions,
   matching, faculty review and submission are built (see `docs/FACE_RECOGNITION.md`). The default thresholds are
   untested with real consented photos in a real classroom; calibrate them before production use. Windows
   install of dlib-bin is verified only as a wheel-availability check, not a run on Windows.
2. **Substitute faculty assignment.** The model and screens are not built. Currently a period's faculty can
   be changed only by deleting and recreating the period (blocked once attendance exists).
3. **OD approval chain.** The brief specifies coordinator review then HOD decision. Only the HOD decides now.
   Coordinators are notified of new requests.
4. **Notifications.** Individual mark-as-read is not implemented (mark-all is). Email is not implemented.
5. **Admin department editing.** Departments can be created but not renamed or deleted.
6. **Student profile editing and deactivation UI** beyond enrollment toggle; bulk photo upload.
7. **Department-wise and year-wise timetable print views**; the section and faculty views are implemented.
8. **Faculty student-level permission approval with photos** and the coordinator "notify" for permissions.
9. **Attendance-correction approval by HOD** for corrections older than the faculty window (currently
   refused).
10. **Background PDF/Excel generation for large reports**; reports are generated synchronously.
11. **Offline conflict resolution.** Drafts sync when the browser reconnects, and the server is authoritative.
    A concurrent edit by two devices is not merged field-by-field; the later save wins. Submitted attendance
    is never overwritten.
12. **Attendance target calculator** uses overall attendance, not subject-specific, in the dashboard card
    (the API and report filters support subjects).
13. **Test coverage gaps:** no browser/UI automation tests; no load tests; the PDF visual layout is checked
    for validity only.
14. **Windows execution** of `scripts/setup_windows.ps1` and the PowerShell commands has not been run on Windows.

## Design decisions

- **Models in one module** (`app/models.py`) rather than a `models/` package. The file is small enough to read
  in one place, and the structure can be split later without changing behaviour.
- **Services hold the rules;** routes stay thin. This is what makes the workflows testable without HTTP.
- **Flask-Login role on `User`,** with a `faculty` or `student` profile row for role-specific data.
  Coordinators also have a faculty profile because they teach.
- **HOD is not a faculty profile.** HODs manage but do not take attendance.
- **Permissions and OD are non-destructive:** they never delete attendance; they only add credit or record
  times.
- **Credit policies are settings,** not code, so the college can change them.
- **Drafts are stored on the server** and also in the browser so a page refresh or a temporary network drop does
  not lose work. The UI shows "Saved" only after the server replies.
- **Attendance sessions are created only on the period's weekday,** inside the correction window, and never on a
  holiday or a future date. Viewing a past submitted session is always allowed.
- **Demo passwords** are in the README and the seed script for development only. Accounts created in the app get a random
  temporary password shown once to the administrator.
- **SQLite for tests and development; PostgreSQL verified** with the same migrations and the same test
  smoke suite.
