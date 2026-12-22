# Performance & load testing

## Design choices

- **Indexes** on the hot paths:
  - occurrence `(tenant, start_at)`, `(status, attendance_close_at)` and `(trainer, start_at)`
  - attendance `(occurrence, student)` (unique), `(student, occurrence)`, `(batch, status)` and `(tenant, status)`
  - eligibility `(student, occurrence)`
- **Reports use SQL aggregation** (`values().annotate(Count/Sum filter=…)`). No attendance rows are loaded into Python. Measured on the demo data (about 650 records): dashboard 18 queries / 50 ms, management report 23 queries / 77 ms, batch report 17 queries / 40 ms.
- `select_related` and `prefetch_related` in lists. Pagination is 25–50 rows.
- Small frontend: Bootstrap and HTMX from CDN, one 2 KB helper script. Chart.js loads only on report pages. Static files are compressed and hashed by WhiteNoise.
- No polling except the trainer's live count (every 30 s, only while a session is open) and the classroom display (once per QR rotation).
- Passwords use **Argon2**. With Django's default PBKDF2 (1 M iterations) one login cost about 1.0 s of CPU on the test machine. Argon2 costs about 0.07 s with comparable or better security, and it releases the GIL.

## Running the load test

```bash
# server under test (relax per-IP limits, since all simulated users share one IP)
LOGIN_RATE_LIMIT=10000/m THROTTLE_AUTH=10000/min THROTTLE_ATTENDANCE=10000/min \
  gunicorn config.wsgi:application -c gunicorn.conf.py
# client
python scripts/load_test.py --base http://127.0.0.1:8000 --users 60 --admins 3 --ramp 5
```

Each simulated student:

1. logs in
2. opens the dashboard
3. lists their sessions through the API
4. checks in remotely to the open demo session
5. reloads the dashboard

Admins load the dashboard and two reports at the same time.

## Results recorded during development

These numbers come from Windows with Django's **single-process development server** (`runserver`), SQLite, and the client on the same machine. That setup is much weaker than production: one process shares one GIL, and the listen backlog is about 10 sockets. Expect better numbers under Gunicorn with several workers on Linux and PostgreSQL. **Re-run the script on your target host before go-live.**

**30 students + 2 admins**

| Step | p50 | p95 | Target |
|---|---|---|---|
| check-in | 0.83 s | 2.72 s | 2 s |
| student dashboard | 0.95 s | 1.99 s | 3 s |
| admin dashboard | 0.71 s | 0.71 s | 3 s |
| report | 1.89 s | 2.51 s | 3 s |
| login | 3.95 s | 5.24 s | 2 s |

**60 students + 3 admins:** the dev server refused about 12 of 63 connections (listen backlog). Successful logins: p50 5.0 s. Check-in: p50 0.6 s, p95 2.05 s.

Login under a burst is the bottleneck on a single process: password hashing is CPU work by design. In practice, students stay signed in for 30 days (`SESSION_COOKIE_AGE`), so the start of a class produces check-ins, not logins.

To scale:

- raise `WEB_CONCURRENCY` (Gunicorn workers), about 2 per vCPU
- give PostgreSQL its own small instance
- use a CDN for static files if many students are on slow mobile networks
