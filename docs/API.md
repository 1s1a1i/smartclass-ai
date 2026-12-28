# SmartClass AI — API reference

All responses are JSON for `/api/*`. Errors use `{"ok": false, "error": "message"}` with an HTTP status:
`400` invalid input, `403` role not allowed, `404` not found, `409` the rule forbids the change.
Authentication is the Flask-Login session cookie. Writes must include the CSRF token in the
`X-CSRFToken` header (the page meta tag `csrf-token` provides it).

## Attendance draft autosave

`POST /api/attendance/<session_id>/draft` — roles: `faculty`, `coordinator` (assigned faculty only)

Request body:
```json
{
  "updates": {
    "12": {"status": "present", "arrival_time": "09:15", "remarks": ""},
    "13": {"status": "late",    "arrival_time": "09:22", "remarks": "bus"}
  }
}
```
- `status`: `present | absent | late | od | permission | unmarked`
- `arrival_time`: `HH:MM` or `null`
- Keys are student ids in the session.

Success `200`:
```json
{"ok": true, "saved_at": "2026-12-28T04:05:11.123456Z", "session_id": 7, "status": "draft"}
```
The browser shows "Saved" only after this response. Submitted sessions return `409`.

## Admin statistics

`GET /api/stats/admin` — role: `admin`

```json
{
  "ok": true,
  "daily": [{"date": "2026-12-14", "percentage": 84.12}],
  "departments": [{"code": "CSE", "percentage": 81.5}],
  "today_distribution": {"present": 40, "absent": 5, "late": 3}
}
```
`percentage` is `null` on days without submitted attendance.

## Student statistics

`GET /api/stats/student` — role: `student` (own record only)

```json
{"ok": true, "percentage": 88.5, "eligible": 40, "credited": 35.4,
 "counts": {"present": 30, "absent": 4, "late": 2, "od": 1, "permission": 0, "unmarked": 0}}
```

## Reports

`GET /reports/export?format=xlsx|pdf|csv&date_from=YYYY-MM-DD&date_to=YYYY-MM-DD&department_id=&section_id=&subject_id=&faculty_id=&student_id=&status=&title=`

Roles: admin, HOD (own department), faculty (own periods), coordinator (own sections).
Returns a file download. Invalid dates or unsupported formats redirect back with a message.

## Form endpoints (HTML)

Each route accepts form posts with a CSRF token. The authoritative list is in `app/routes/`:

| Area | Examples |
|---|---|
| Auth | `GET/POST /auth/login`, `POST /auth/logout`, `GET/POST /auth/change-password` |
| Admin | `/admin/students/new`, `/admin/students/import`, `/admin/students/import/confirm`, `/admin/settings` |
| HOD | `/hod/timetable` (GET filters, POST add), `/hod/timetable/<id>/delete`, `/hod/od/<id>/decide` |
| Faculty | `/faculty/attendance/<period_id>?date=` (GET/POST), `/faculty/attendance/<period_id>/correct/<record_id>`, `/faculty/permissions` |
| Student | `/student/od` (POST with optional document), `/student/permission` (POST) |
| Coordinator | `/coordinator/notify-shortage` |
| Common | `/notifications`, `/notifications/mark-all-read`, `/sw.js` |
