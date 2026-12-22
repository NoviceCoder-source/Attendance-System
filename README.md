# White-label Student Attendance Management System

A lightweight, multi-tenant Django application that runs session-wise attendance for coaching and training institutes **automatically from the calendar**. Trainers don't need to start sessions, generate QR codes or mark routine attendance.

- **Stack:** Python 3.12+, Django 5.2, PostgreSQL, Gunicorn, WhiteNoise, Django templates + Bootstrap 5 + HTMX, Chart.js, DRF (API only), qrcode, OpenPyXL, ReportLab.
- **Architecture:** a modular monolith with no Redis, Celery, WebSockets or SPA. It runs on one small instance plus PostgreSQL.

## Features

| Area | What it does |
|---|---|
| White-label / multi-tenant | Each institute has its own name, logo, favicon, colours, contact details, login text, report footer, timezone, subdomain or custom domain, and attendance policy. Data is strictly isolated per tenant. |
| Roles | Platform Super Admin, Institute Admin, Center Manager (limited to assigned centers), Coordinator, Trainer, Student. Each role has its own interface. |
| Centers | GPS coordinates, geofence radius, timezone, operating hours, and a secret classroom-display link. |
| Students / courses / batches | Registration (single or CSV import), unique IDs, multi-batch enrolment, batch transfer with history, statuses, and device registry. |
| Calendar | One-time, daily, weekly (multi-day, every N weeks), monthly and custom-date schedules. Holidays, rescheduling, cancellation and trainer substitution apply to one occurrence without touching the series. Center, batch and trainer timetables. |
| Multi-batch sessions | **One session can serve many batches and centers.** Eligible students are derived from active enrolments, de-duplicated, and keep their original batch attribution. |
| Automatic attendance engine | Attendance opens 30 min before and closes 30 min after each occurrence (configurable). Late, partial and early-departure statuses are computed. Non-attendees are marked absent automatically. Processing is idempotent. |
| Physical | Two methods, chosen per institute in *Attendance settings*: **QR + GPS** (default) or **GPS only** (no classroom screen; the student taps *Check in here* and the nearest mapped center's geofence is checked). QR + GPS uses a rotating signed QR (20 s) per occurrence and center, a one-time GPS geofence check, location-accuracy check, device registration, mock-location heuristics, and duplicate prevention. An auto-refreshing classroom screen shows the QR. |
| Remote | No GPS. Authenticated, session-specific signed token. Participation confirmations at random intervals (an open tab is not proof). Suspicious-device flags go to trainers for verification. |
| Hybrid | Physical and remote students in the same occurrence. Each student's mode is stored, and both feed the same reports. |
| Reports | Daily, weekly, monthly, quarterly, yearly or custom periods. Student, batch, center, course, category, trainer and declining-attendance reports. Minute-based and session-count percentages. Excel and PDF exports. All aggregation runs in SQL. |
| Integrity | DB-level unique attendance per student and occurrence, server timestamps, correction requests, audited overrides, an immutable audit log, and an evidence trail of every attempt. |
| Notifications | In-app always; email when SMTP is configured. Upcoming session, absence, low attendance, reschedule/cancel, and correction outcome. The design is pluggable, so WhatsApp can be added later. |
| PWA | Installable on phones, with a minimal service worker. |

> GPS, QR and device checks make proxy attendance **harder**, not impossible. Browsers cannot prove a location is real or that a device is unique. Suspicious cases are flagged for human review.

## Quick start (local)

```bash
python -m venv .venv
.venv\Scripts\activate          # Windows  (Linux/macOS: source .venv/bin/activate)
pip install -r requirements.txt
copy .env.example .env          # then set DEBUG=True and a SECRET_KEY (DATABASE_URL optional)
python manage.py migrate
python manage.py seed_demo      # demo institute, users, sessions, 4 weeks of history
python manage.py runserver
```

Open http://127.0.0.1:8000/login/?t=bignalytics. Demo password for every account: `Demo@12345`. Change it with `seed_demo --password`.

| Role | Username |
|---|---|
| Platform super admin | `platform` |
| Institute admin | `bignalytics-admin` |
| Center manager (VN) | `bignalytics-vn-manager` |
| Coordinator | `bignalytics-coordinator` |
| Trainer | `bignalytics-trainer1` |
| Student | `DA101` (on the institute login page) |

The demo includes **"Doubt-Clearing (live demo)"**, a hybrid session that is open right now. Open *Centers → Bhawarkua → Classroom QR display* for the rotating QR, or sign in as `DA101` and use *Join remotely*.

Full guide: [docs/local-installation.md](docs/local-installation.md).

## Running tests

```bash
python manage.py test tests
```

98 tests cover recurrence rules, multi-batch eligibility, tenant and center isolation, permissions, QR expiry and tampering, geofencing, GPS-only check-in, duplicates, remote, hybrid and partial attendance, finalization and idempotency, rescheduling and cancellation, corrections and audit, reports and exports, the API, and page smoke tests. Load test: [`scripts/load_test.py`](scripts/load_test.py) (see [docs/performance.md](docs/performance.md)).

## Scheduled processing

Correctness does **not** depend on a scheduler. Overdue sessions are finalized by any of these:

1. `python manage.py reconcile_attendance` from cron or the docker-compose `scheduler` service (every 5 min is plenty).
2. An external scheduler calling `POST /api/v1/cron/reconcile/` with header `X-Cron-Secret: $CRON_SECRET`.
3. **Opportunistic reconciliation** during normal requests, at most once a minute per worker.

All three are idempotent and safe to run together.

## Documentation

- [Architecture & data model](docs/architecture.md)
- [Local installation](docs/local-installation.md)
- [Render deployment](docs/deploy-render.md) (free setup with Neon and cron-job.org)
- [Vercel integration](docs/deploy-vercel.md)
- [Hostinger WordPress integration](docs/integrate-wordpress.md)
- [Hostinger VPS deployment](docs/deploy-vps.md)
- [Database backup & restore](docs/backup-restore.md)
- [REST API](docs/api.md)
- [Performance & load testing](docs/performance.md)
- [User guide (per role)](docs/user-guide.md)

## Project layout

```
config/              settings (env-driven), urls, wsgi
apps/common          tenant base model, roles/permissions, CRUD base views, rate limiting, middleware
apps/tenants         Tenant, TenantSettings, Center, branding, platform console, seed_demo
apps/accounts        User (role + tenant), TrainerProfile, login (student-ID aware), staff
apps/academics       Course, Batch, Student, BatchEnrollment, DeviceRegistry, CSV import
apps/scheduling      Session, SessionBatch, SessionCenter, SessionSchedule, SessionOccurrence,
                     SessionEligibility, Holiday + scheduling engine
apps/attendance      SessionAttendance, AttendanceVerification, AttendanceCorrectionRequest,
                     QR / GPS / device checks, engine, reconcile command, student/trainer views
apps/reports         SQL aggregation services, dashboards, Excel/PDF exports
apps/notifications   in-app + email notifications
apps/audit           immutable AuditLog
apps/api             DRF endpoints for external frontends and schedulers
templates/ static/   Bootstrap 5 UI, PWA
deploy/              nginx, systemd, crontab samples
frontend-vercel/     optional static student frontend (REST API)
scripts/load_test.py stdlib load test
```
