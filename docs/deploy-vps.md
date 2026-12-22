# Hostinger VPS (or any Ubuntu server)

A 1 vCPU / 2 GB VPS comfortably serves several hundred students. Choose Docker or a native install.

## Option A — Docker Compose

```bash
sudo apt update && sudo apt install -y docker.io docker-compose-plugin
git clone <repo> /srv/attendance && cd /srv/attendance
cp .env.example .env && nano .env      # SECRET_KEY, ALLOWED_HOSTS, CSRF_TRUSTED_ORIGINS, POSTGRES_PASSWORD…
docker compose up -d --build
docker compose exec web python manage.py createsuperuser
```

The stack runs PostgreSQL (with a persistent volume), the web app on port 8000 and the scheduler loop. Put Nginx with HTTPS in front (see the Nginx step in Option B, and proxy to `127.0.0.1:8000`).

Update:

```bash
git pull && docker compose up -d --build
```

## Option B — Native (Gunicorn + Nginx + systemd)

```bash
sudo apt update && sudo apt install -y python3.12 python3.12-venv postgresql nginx certbot python3-certbot-nginx
sudo adduser --system --group --home /srv/attendance attendance
sudo -u postgres psql -c "CREATE USER attendance WITH PASSWORD 'strong-password';"
sudo -u postgres psql -c "CREATE DATABASE attendance OWNER attendance;"

sudo -u attendance -H bash
cd /srv/attendance && git clone <repo> .
python3.12 -m venv .venv && .venv/bin/pip install -r requirements.txt
cp .env.example .env && nano .env
#   DATABASE_URL=postgres://attendance:strong-password@localhost:5432/attendance
#   MEDIA_ROOT=/srv/attendance/media  SERVE_MEDIA=False
set -a; . ./.env; set +a
.venv/bin/python manage.py migrate
.venv/bin/python manage.py collectstatic --noinput
.venv/bin/python manage.py createsuperuser
exit
```

Install the services:

```bash
sudo cp /srv/attendance/deploy/attendance.service /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now attendance
sudo cp /srv/attendance/deploy/nginx.conf /etc/nginx/sites-available/attendance   # edit server_name
sudo ln -s /etc/nginx/sites-available/attendance /etc/nginx/sites-enabled/
sudo nginx -t && sudo systemctl reload nginx
sudo certbot --nginx -d attendance.example.com
```

Scheduler and backups (as the `attendance` user):

```bash
sudo -u attendance crontab /srv/attendance/deploy/crontab.txt
```

After HTTPS works, set these in `.env`, then run `sudo systemctl restart attendance`:

```
SECURE_SSL_REDIRECT=True
SECURE_HSTS_SECONDS=31536000
```

## Health and logs

- `curl https://attendance.example.com/healthz/` returns `{"status":"ok","database":true}`
- `journalctl -u attendance -f` (native) or `docker compose logs -f web`
