# Deploying on Render (free setup)

This guide puts the app online at no cost:

| Part | Service | Free plan notes |
|---|---|---|
| Web app | **Render** free web service | Sleeps after ~15 min without traffic; the next request wakes it (30–60 s) |
| Database | **Neon** free PostgreSQL | Does not expire. The database pauses when idle and resumes on the next query |
| Scheduler | **cron-job.org** (or any external scheduler) | Calls the reconcile endpoint every 5 min and keeps the app awake |

> ⚠️ Do **not** use Render's own free PostgreSQL for real data: it is deleted 30 days after creation. `render.yaml` therefore expects an external `DATABASE_URL`.

Free plans change over time; check each provider's current limits when you sign up.

## 1. Push the code to GitHub

```bash
git remote add origin https://github.com/<you>/<repo>.git
git push -u origin main
```

`.gitignore` already keeps `.env`, `db.sqlite3`, `.venv/` and `media/` out of the repository. A private repository works fine with Render.

## 2. Create the database on Neon

1. Sign up at neon.tech and create a project (pick the region closest to your Render region, e.g. Singapore for India).
2. Create a database named `attendance`.
3. Copy the **direct** connection string (turn *off* "Connection pooling", so the host does **not** contain `-pooler`). It looks like:

   ```
   postgresql://user:password@ep-xxxx.ap-southeast-1.aws.neon.tech/attendance?sslmode=require
   ```

   Keep it secret: it contains the password.

## 3. Create the web service on Render

1. In Render: **New → Blueprint**, connect GitHub and select the repository.
2. Render reads `render.yaml` and creates `attendance-web`. It asks for `DATABASE_URL`: paste the Neon string.
3. `SECRET_KEY` and `CRON_SECRET` are generated automatically.
4. Pick the same region as Neon, then **Apply**. The first build takes a few minutes. Migrations run on every start.
5. Open `https://<your-app>.onrender.com/healthz/` to check it is up.

## 4. Create the first admin user

Free Render services have no Shell, so run the command **from your own computer**, pointed at the Neon database (PowerShell, inside the project folder with the virtualenv active):

```powershell
$env:DATABASE_URL = "postgresql://...neon.tech/attendance?sslmode=require"
$env:SECRET_KEY = "any-local-value"
python manage.py migrate
python manage.py createsuperuser
Remove-Item Env:DATABASE_URL
```

Then sign in at `/django-admin/` and set the user's role to **Platform Super Admin**.
For a demo instead, run `python manage.py seed_demo --password "choose-a-strong-one"` the same way.

## 5. Free scheduling with cron-job.org

1. In Render, open `attendance-web` → **Environment** and copy the value of `CRON_SECRET`.
2. At cron-job.org, create a job:
   - URL: `https://<your-app>.onrender.com/api/v1/cron/reconcile/`
   - Method: **POST** (Advanced tab)
   - Header: `X-Cron-Secret: <CRON_SECRET>`
   - Schedule: every 5 minutes (you can limit it to class hours)
3. Save and use "Test run": the response should be `200`.

This finalizes attendance sessions on time and keeps the free instance awake while the job runs. Without it the app still works: the first requests after waking trigger **opportunistic reconciliation**.

Note: Render's free plan includes a monthly limit of instance hours for all your free services together. One service pinged all month fits in it; if you add more free services, limit the job to class hours.

## 6. Environment variables

| Variable | Notes |
|---|---|
| `DATABASE_URL` | Neon connection string (entered in step 3) |
| `SECRET_KEY` | generated |
| `CRON_SECRET` | generated; used by the external scheduler |
| `DEBUG` | `False` |
| `ALLOWED_HOSTS` | add custom domains, comma-separated (the `onrender.com` host is added automatically) |
| `CSRF_TRUSTED_ORIGINS` | `https://your-domain` for custom domains |
| `EMAIL_*`, `DEFAULT_FROM_EMAIL` | optional SMTP |
| `FRAME_ANCESTORS` | e.g. `https://www.your-wordpress-site.com` to allow iframe embedding |
| `WEB_CONCURRENCY` | Gunicorn workers (2 for the free 512 MB instance) |

## 7. Custom domain (optional)

In Render: `attendance-web` → **Settings → Custom Domains**, add your domain and create the DNS record it shows. Then add the domain to `ALLOWED_HOSTS` and `https://<domain>` to `CSRF_TRUSTED_ORIGINS`. HTTPS certificates are free and automatic.

## 8. Media (logos)

Render's free disk is wiped on every deploy and restart, so uploaded logos disappear and must be uploaded again. Logos are small and the app works without them. For permanent storage, move to a paid instance with a Render Disk mounted at `/opt/render/project/src/media` and set `MEDIA_ROOT` to that path.

## 9. Updating the site

Push to the `main` branch; Render rebuilds and redeploys automatically.

## 10. Docker alternative

Render can also build the included `Dockerfile` (**New → Web Service → Docker**). Set the same environment variables. The image runs migrations and starts Gunicorn on `$PORT`.
