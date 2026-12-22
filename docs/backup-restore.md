# Database backup & restore

Attendance records are institutional records. Back them up daily, keep copies off the server, and **test a restore** at least once.

## Backup

```bash
# custom format (compressed, restorable selectively)
pg_dump "$DATABASE_URL" --format=custom --no-owner --file attendance-$(date +%F).dump
```

| Environment | How |
|---|---|
| Docker Compose | `docker compose exec -T db pg_dump -U attendance -Fc attendance > attendance-$(date +%F).dump` |
| VPS | `deploy/crontab.txt` already schedules a nightly `pg_dump` with 14-day retention. Copy `/srv/backups` off-server (rclone, scp, object storage). |
| Render (paid DB) | automatic daily backups/point-in-time recovery depending on plan; you can also run `pg_dump` with the external connection string. **Free databases expire after 30 days, and backups don't save you from that.** |

Also back up the `media/` folder (logos) and keep your `.env` (especially `SECRET_KEY`) in a password manager. Changing `SECRET_KEY` logs everyone out and invalidates device hashes and QR tokens; it does not affect stored attendance.

## Restore

```bash
# into an empty database
createdb attendance_restored
pg_restore --no-owner --dbname "postgres://user:pass@host:5432/attendance_restored" attendance-2026-01-31.dump
# point DATABASE_URL at it, then:
python manage.py migrate      # applies any newer migrations
```

| Environment | How |
|---|---|
| Docker Compose | `docker compose exec -T db pg_restore -U attendance -d attendance --clean --if-exists < attendance-2026-01-31.dump` |

## Moving between hosts

Run `pg_dump` from the old host and `pg_restore` into the new one. Set the same `SECRET_KEY` and redeploy. No code or architecture changes are needed.

## Data export without database access

Institute admins can export Excel or PDF reports at any time (*Reports → Export*). The Django admin (`/django-admin/`) offers read access for platform admins.
