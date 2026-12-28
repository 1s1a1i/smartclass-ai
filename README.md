# SmartClass AI — College Attendance & Classroom Management

A Flask web application for period-wise college attendance: timetable with conflict detection,
manual attendance with drafts and corrections, late-arrival suggestions, classroom permissions,
On Duty (OD) approvals, role-based dashboards, Excel/CSV/PDF reports and a PWA shell.

**Manual attendance works without any AI component.** The optional AI face-recognition module is
**not part of this release** (see `PROJECT_PROGRESS.md`).

---

## 1. Features in this release

| Area | Status |
|---|---|
| Roles: admin, HOD, faculty, class coordinator, student (separate dashboards) | Done |
| Login/logout, hashed passwords, forced password change at first login, admin password reset, account deactivation, login rate limiting, CSRF on every form | Done |
| Departments, sections, subjects, classrooms, holidays, policy settings | Done |
| Students: create, search/filter, photograph upload, enrollment and consent flags, Excel bulk import with preview (all-or-nothing) and template download | Done |
| Faculty & HOD accounts, coordinator assignment | Done |
| Timetable: periods by day, section and faculty views; conflict detection (faculty, section, classroom, invalid times, overlapping periods, duplicate period numbers) | Done |
| Current-class detection for the logged-in faculty | Done |
| Attendance sessions: one per period per date (DB-enforced), unmarked by default, draft autosave, submit rules, read-only after submit, reasoned corrections with append-only history and a correction window | Done |
| Late suggestion from arrival time and grace period (faculty confirms) | Done |
| Classroom permissions: approve/reject, departure, return, minutes outside, overdue indicator; never converts present to absent | Done |
| OD requests with categories, documents, overlap prevention, HOD approve/reject (never automatic) | Done |
| Attendance engine: configurable late/OD/permission credit, approved OD converts absence to credit, unsubmitted and cancelled sessions excluded, 75% default threshold, target calculator | Done |
| Dashboards with Chart.js charts (admin, student) fed from the database | Done |
| Reports: attendance report in Excel, CSV and PDF with role-scoped filters | Done (see gaps) |
| Notifications with read/unread (mark-all) | Partly (see gaps) |
| Mobile-friendly layout, bottom navigation for faculty, PWA manifest, service worker for the app shell, local draft backup | Done |
| AI-assisted attendance | **Not implemented** |
| Substitute faculty assignment, department/year-wise timetable print views, email notifications | **Not implemented** |

Full list of what remains: `PROJECT_PROGRESS.md`.

---

## 2. Requirements

- Python 3.12 or 3.13
- Windows 10/11 with PowerShell (also works on Linux/macOS)
- Optional: PostgreSQL 14+ for production; SQLite is used automatically for local development

## 3. Local setup on Windows (PowerShell)

Run these commands from the project folder (`smartclass-ai`):

```powershell
# 1. Create a virtual environment
python -m venv .venv

# 2. Activate it (if scripts are blocked, run the Set-ExecutionPolicy line first)
Set-ExecutionPolicy -Scope Process Bypass
.\.venv\Scripts\Activate.ps1

# 3. Install dependencies
python -m pip install --upgrade pip
pip install -r requirements.txt

# 4. Configure environment variables (copy the template, then edit SECRET_KEY)
Copy-Item .env.example .env
notepad .env

# 5. Initialise the database by applying migrations
$env:FLASK_APP = "run.py"
flask db upgrade

# 6. Load the fictional demonstration data
python -m scripts.seed_demo

# 7. Start the application
python run.py
```

Open **http://localhost:8000** in a browser.

One-step alternative for steps 1–6: `powershell -ExecutionPolicy Bypass -File scripts\setup_windows.ps1`

Run the test suite:

```powershell
pytest -q
```

Tests use an in-memory SQLite database and do not need PostgreSQL or any camera.

### Environment variables

| Variable | Purpose | Default |
|---|---|---|
| `SECRET_KEY` | Session signing key. **Set a long random value in any shared environment.** | development placeholder (warning logged) |
| `DATABASE_URL` | e.g. `postgresql://user:pass@host:5432/db`. Empty = SQLite in `instance/smartclass.db` | SQLite |
| `UPLOAD_FOLDER` | Where photos and documents are stored | `instance/uploads` |
| `COLLEGE_NAME` | Shown in the header and exported reports | Demo Institute of Technology |
| `SESSION_COOKIE_SECURE` | `true` in production (HTTPS only cookies) | `false` |

A `.env` file is loaded automatically. Never commit `.env`.

---

## 4. Demonstration accounts (development only)

All demo accounts use the password **`Demo@2026`**. These exist only in the fictional seed data.
Change them, or never seed a shared or production database.

| Role | Username(s) | What they can see |
|---|---|---|
| Super admin | `admin` | Entire college |
| HOD | `hod.cse`, `hod.aids`, `hod.ece`, `hod.mech`, `hod.civil` | Own department |
| Faculty | `faculty01` … `faculty15` | Own timetable and attendance |
| Class coordinator | `faculty01` … `faculty15` (the three faculty of each department coordinate its sections and log in to the coordinator view; they can also open their own classes) | Assigned sections |
| Student | lowercase roll number, e.g. `cse1001` | Own record |

Seeded data: 5 departments, 15 sections (Y1 A, Y1 B and Y2 A per department),
15 faculty, 5 HODs, 150 students, weekly timetable (285 periods, conflict-free), three weeks of
submitted attendance, sample OD and permission requests.

To see what a faculty member's day looks like, log in as `faculty01`. Attendance for past dates is
read-only, and corrections require a reason.

---

## 5. Using the app

**Admin:** create departments, sections, subjects, classrooms, then faculty/HOD accounts and
students (single or Excel). Set the policy (minimum %, grace minutes, late/OD/permission credit,
correction window) under *Policy settings*. Download the import template from *Excel import*.

**HOD:** build the timetable (*Timetable*) — conflicts are refused with a clear reason. Approve or
reject OD requests (*OD approvals*). The dashboard lists low-attendance students and started classes
that have not been submitted.

**Faculty:** *Today* lists your classes and highlights the current one. Open a class to mark
students (status, arrival time, remarks). Drafts save automatically; **Submit** requires every student
to have a status, so nobody is counted absent by accident. After submission, use **Correct** with a
reason. *Permissions* approves requests and records departures and returns.

**Student:** dashboard with overall and subject-wise attendance, weekly trend, the target calculator,
history, OD requests (with an optional supporting document) and permission requests.

**Reports:** choose filters and download Excel, PDF or CSV. Each export includes the college name,
title, generation time, totals and the percentage.

---

## 6. API overview

JSON endpoints used by the dashboards (session-authenticated, CSRF-protected for writes). See
[docs/API.md](docs/API.md) for details.

- `POST /api/attendance/<session_id>/draft` — autosave a draft (faculty/coordinator)
- `GET /api/stats/admin` — daily attendance, department averages, today's distribution (admin)
- `GET /api/stats/student` — the student's own percentage and counts (student)

Form endpoints (HTML) are documented by their routes in `app/routes/`.

---

## 7. Deployment

### Docker (local or any container host)

```bash
export POSTGRES_PASSWORD=choose-a-strong-password
export SECRET_KEY=$(python -c "import secrets;print(secrets.token_urlsafe(48))")
docker compose up --build
```

The container runs `flask db upgrade` then starts gunicorn on port 8000. Seed demo data with
`docker compose exec web python -m scripts.seed_demo` **only** on a demo database.

### Render

`render.yaml` defines a Python web service and a managed PostgreSQL database. The pre-deploy command
runs migrations. Uploads need a persistent disk mounted at `/var/data/uploads` (a paid Render feature);
without one, uploaded photos are lost on redeploy.

### Railway / other hosts

Set `SECRET_KEY`, `DATABASE_URL` (PostgreSQL), `UPLOAD_FOLDER` to a persistent volume, then use the
start command `gunicorn --bind 0.0.0.0:$PORT --workers 2 --timeout 60 run:app` after `flask db upgrade`.

### HTTPS

Terminate TLS at the platform load balancer (Render/Railway do this automatically). Cookies are set
`HttpOnly` and `SameSite=Lax`. Set `SESSION_COOKIE_SECURE=true` in production so they are sent over HTTPS only.

### Cloud limits

Cloud servers cannot see a classroom webcam. The attendance flows here are fully manual and work
from any browser, including phones. Camera-based suggestions would have to run on a laptop or a
local machine that sends results to the server (not implemented in this release).

---

## 8. Database

- Models: `app/models.py`. Migrations: `migrations/versions/` (applied with `flask db upgrade`).
- Uniqueness enforced by the database: one `attendance_sessions` row per (period, date); one
  `attendance_records` row per (session, student); unique roll numbers, usernames, section keys.
- Check constraints: valid roles, statuses, `start_time < end_time`, `day_of_week` 0–6.
- Diagrams: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) (ER diagram and workflows).

---

## 9. Privacy and security

- Passwords are hashed (Werkzeug, scrypt by default). No credentials are stored in the code.
- Student photographs and documents are served only to authorised roles; students may open only their
  own OD documents.
- Every write goes through CSRF protection; all role checks are enforced on the server.
- Login is rate-limited (5 failures per 15 minutes per username and per IP address).
- The app does not record continuous video. The AI module that would have needed camera access is not included.
- The browser caches only the application shell (CSS/JS/icons). Pages and API responses are never cached.
  Unsynced attendance drafts are kept in the browser's local storage until the server confirms them.
- Demo data is fictional. Do not load real student personal information into a development environment.

---

## 10. Project layout

```
app/            Flask application (factory in __init__.py, config, models, routes, services, templates, static)
migrations/     Alembic migrations
scripts/        seed_demo.py (demo data), setup_windows.ps1
tests/          pytest suite (SQLite in-memory)
docs/           Architecture, ER and API documentation
run.py          Development entry point
Dockerfile, docker-compose.yml, render.yaml
PROJECT_PROGRESS.md   Completed and pending work, design decisions
```

## 11. Licence and data

Fictional demonstration content only. No real student or faculty data is included.
