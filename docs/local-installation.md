# Local installation

## Requirements

- Python 3.12 or newer
- PostgreSQL 14+ (recommended). Without `DATABASE_URL` the app falls back to SQLite for quick experiments only.
- Optional: Docker Desktop

## Option A — Python virtualenv

```bash
git clone <repo> attendance && cd attendance
python -m venv .venv
# Windows: .venv\Scripts\activate    Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env    # Windows: copy .env.example .env
```

Edit `.env`:

```
DEBUG=True
SECRET_KEY=any-long-random-string
DATABASE_URL=postgres://attendance:attendance@localhost:5432/attendance   # optional
```

To create a PostgreSQL database:

```sql
CREATE USER attendance WITH PASSWORD 'attendance';
CREATE DATABASE attendance OWNER attendance;
```

Then:

```bash
python manage.py migrate
python manage.py seed_demo                 # optional demo data
python manage.py createsuperuser           # optional; then set role=PLATFORM_ADMIN in /django-admin/
python manage.py runserver
```

## Option B — Docker Compose (PostgreSQL included)

```bash
cp .env.example .env     # set SECRET_KEY; set DEBUG=False, ALLOWED_HOSTS=localhost,
                         # SESSION_COOKIE_SECURE=False and CSRF_COOKIE_SECURE=False for plain http
docker compose up --build -d
docker compose exec web python manage.py seed_demo
```

The app runs at http://localhost:8000. The `scheduler` service runs `reconcile_attendance` every 5 minutes.

## First real setup (no demo data)

1. Create a platform admin: `python manage.py createsuperuser`, then in `/django-admin/` set its **role** to *Platform Super Admin*.
2. Sign in, open **Institutes → New institute**. This creates the institute and its first Institute Admin.
3. Sign in as that admin and work through, in order:
   - Branding
   - Attendance settings
   - Centers (set GPS coordinates; the coordinates of the building entrance work well)
   - Courses
   - Batches
   - Staff & trainers
   - Students (or CSV import)
   - Sessions
4. On each classroom screen, open the center's **Classroom QR display** link once and leave it running.

## Useful commands

| Command | Purpose |
|---|---|
| `python manage.py test tests` | Run the test suite |
| `python manage.py reconcile_attendance` | Finalize overdue sessions, extend schedules, send reminders |
| `python manage.py reconcile_attendance --low-attendance` | Also send weekly low-attendance alerts |
| `python manage.py seed_demo --reset` | Recreate the demo institute |
| `python scripts/load_test.py` | Concurrent load test |
