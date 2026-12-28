# SmartClass AI — architecture

## 1. Components

```mermaid
flowchart LR
  Browser["Browser / phone (PWA shell)"] -->|HTML forms, fetch JSON| Flask
  subgraph Flask app
    Routes["Blueprints: auth, admin, hod, faculty,
coordinator, student, reports, api"] --> Services["Services: attendance, timetable,
od, permission, report, import, user, settings"]
    Services --> ORM["SQLAlchemy models"]
    Routes --> Security["roles_required, CSRF,
login rate limiter, safe uploads"]
  end
  ORM --> DB[("PostgreSQL in production,
SQLite for development")]
  Services --> Files[("Uploads: photos, OD documents")]
```

- **Routes** handle HTTP, parsing and flashing. They hold no business rules.
- **Services** own the rules: timetable conflicts, attendance state changes, the calculation engine,
  OD and permission transitions, report scope, and import validation. They can be tested without HTTP.
- **Security** applies role checks on the server for every page and API call.
- **Database constraints** back the application rules (duplicate sessions and records are refused by the
  database even if application code is bypassed).

## 2. Entity-relationship diagram

```mermaid
erDiagram
  DEPARTMENTS ||--o{ SECTIONS : has
  DEPARTMENTS ||--o{ SUBJECTS : offers
  DEPARTMENTS ||--o{ FACULTY : employs
  USERS ||--o| FACULTY : "profile of"
  USERS ||--o| STUDENTS : "profile of"
  SECTIONS ||--o{ STUDENTS : enrolls
  FACULTY |o--o{ SECTIONS : "coordinates"
  SECTIONS ||--o{ PERIODS : scheduled
  SUBJECTS ||--o{ PERIODS : taught
  FACULTY ||--o{ PERIODS : teaches
  CLASSROOMS ||--o{ PERIODS : hosts
  PERIODS ||--o{ ATTENDANCE_SESSIONS : "one per date"
  ATTENDANCE_SESSIONS ||--o{ ATTENDANCE_RECORDS : "one per student"
  STUDENTS ||--o{ ATTENDANCE_RECORDS : has
  ATTENDANCE_RECORDS ||--o{ ATTENDANCE_CORRECTIONS : "history"
  STUDENTS ||--o{ OD_REQUESTS : submits
  STUDENTS ||--o{ PERMISSION_REQUESTS : requests
  PERIODS ||--o{ PERMISSION_REQUESTS : "for class"
  USERS ||--o{ NOTIFICATIONS : receives
  USERS ||--o{ AUDIT_LOGS : performs
  HOLIDAYS {
    date date UK
  }
  ATTENDANCE_SESSIONS {
    int period_id FK
    date date
    string status "draft|submitted|cancelled"
    UK period_date "unique (period_id, date)"
  }
  ATTENDANCE_RECORDS {
    int session_id FK
    int student_id FK
    string status "present|absent|late|od|permission|unmarked"
    time arrival_time
    UK session_student "unique (session_id, student_id)"
  }
```

Not yet modelled: `FaceProfiles` (AI module), `SubstituteAssignments`, and a separate `ODApprovals`
table (the approval is stored on `od_requests`; see PROJECT_PROGRESS.md).

## 3. Main workflows

### 3.1 Taking attendance (faculty)

```mermaid
flowchart TD
  A[Faculty opens Today] --> B{Class in progress?}
  B -- yes --> C[Highlighted as current period]
  B -- no --> D[Choose a scheduled class]
  C --> E[Open attendance for the date]
  D --> E
  E --> F{Session exists?}
  F -- yes --> G{Submitted?}
  G -- yes --> H[Read-only; Correct with a reason]
  G -- no --> I[Mark students; autosave drafts]
  F -- no --> J{Holiday / future / outside window / wrong weekday?}
  J -- yes --> X[Refused with reason]
  J -- no --> K[Create session with every student unmarked] --> I
  I --> L{Every student marked?}
  L -- no --> M[Submit refused: N unmarked]
  L -- yes --> N[Submit: session locked, analytics update]
```

### 3.2 OD request

```mermaid
flowchart LR
  S[Student submits OD] --> O{Overlaps own OD?}
  O -- yes --> R1[Refused]
  O -- no --> P[Pending]
  P --> H[HOD approves or rejects with remarks]
  H -- approved --> A[Absences inside the OD window count as OD credit]
  H -- rejected --> N[Student notified]
```

Nothing is approved automatically.

### 3.3 Classroom permission

```mermaid
flowchart LR
  R[Request by student or created by faculty] --> D{Faculty decision}
  D -- reject --> X[Closed; attendance unchanged]
  D -- approve --> E[Approved with expected return]
  E --> Dep[Departure recorded]
  Dep --> Ret[Return recorded; minutes outside calculated]
  Ret --> Same[Status stays present]
```

### 3.4 Attendance percentage

Percentage = credited ÷ eligible × 100, where:
- **eligible** = records in submitted sessions (cancelled and draft sessions are excluded; unmarked is never
  counted as absent);
- **credited** = present (1) + late × late credit + approved OD × OD credit + permission × permission
  credit + absent (0). An approved OD window converts an absence into OD credit.
- Policies are configurable in *Policy settings* (defaults: late 1, OD 1, permission 1, minimum 75%).
