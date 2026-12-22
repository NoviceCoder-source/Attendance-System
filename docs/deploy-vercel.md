# Vercel integration (optional)

**The Django backend does not run on Vercel.** Vercel runs static files and short-lived serverless functions. It has no always-on process, no persistent worker and no scheduler suited to this app. Deploy Django on Render, a VPS or any container host. Vercel can optionally serve a lightweight static student frontend that talks to the backend's REST API.

## What is included

`frontend-vercel/` is a dependency-free static page (HTML + Bootstrap CDN + vanilla JS) that:

- loads institute branding from `GET /api/v1/branding/<slug>/`
- signs in with `POST /api/v1/auth/token/` (token authentication, no cookies across origins)
- shows today's sessions, the attendance summary, and remote check-in, participation and check-out

Classroom (QR + GPS) check-in stays in the main app, because the QR code links directly to it.

## Deploy

1. Edit `frontend-vercel/config.js`:

   ```js
   window.ATTENDANCE_CONFIG = { apiBase: "https://attendance.example.com/api/v1", tenant: "your-slug" };
   ```

2. In Vercel: **New Project → import the repo**, set **Root Directory** to `frontend-vercel`, choose Framework *Other*, and leave the build command empty.
3. On the **Django backend**, set:

   ```
   CORS_ALLOWED_ORIGINS=https://your-project.vercel.app
   ```

4. Students sign in with their full username (`<institute-slug>-<student-id>`, e.g. `bignalytics-da101`).

## Environment variables

The static frontend has none; configuration lives in `config.js`, and nothing secret goes there. All secrets stay on the Django backend (see `.env.example`).

## Scheduling

Keep scheduled processing on the backend: Render cron, the VPS crontab, the docker-compose `scheduler` service, or an external scheduler calling `/api/v1/cron/reconcile/`. Do **not** run it from Vercel functions. Even Vercel Cron only triggers HTTP endpoints, and the backend endpoint already exists for exactly that purpose.

## Plan restrictions

Vercel's **Hobby** (free) plan is limited to **personal, non-commercial use**. Using it for a coaching institute's business operations generally requires the **Pro** plan. Check Vercel's current terms before deploying.
