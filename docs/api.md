# REST API (v1)

Base path: `/api/v1/`. The JSON API is for optional external frontends (Vercel), WordPress widgets and schedulers. The main web UI does not need it.

## Authentication

```
POST /api/v1/auth/token/   {"username": "bignalytics-da101", "password": "…"}   ->  {"token": "…"}
Authorization: Token <token>
```

Same-origin browser sessions (cookie + `X-CSRFToken`) are accepted too. Throttles: auth 10/min per IP, attendance 20/min per user (configurable via `THROTTLE_*`).

## Endpoints

| Method | Path | Who | Description |
|---|---|---|---|
| GET | `/me/` | any user | id, name, role, tenant slug |
| GET | `/branding/<slug>/` | public | name, colours, logo, login text, website (no personal data) |
| GET | `/student/sessions/?days=1` | student | eligible occurrences from today (max 14 days), with `state` and a `remote_token` for remote-capable sessions |
| GET | `/student/attendance/?page=N` | student | paginated attendance history |
| GET | `/student/summary/` | student | totals and percentages |
| POST | `/attendance/remote/check-in/` | student | `{"token": remote_token, "device_id": "…"}` |
| POST | `/attendance/remote/ping/` | student | participation confirmation |
| POST | `/attendance/remote/check-out/` | student | check out |
| POST | `/attendance/physical/check-in/` | student | `{"qr_token", "latitude", "longitude", "accuracy", "device_id"}`; institutes using GPS-only check-in send `occurrence_id` instead of `qr_token` |
| GET | `/reports/batches/` | institute staff | last-30-day batch summary |
| POST | `/cron/reconcile/?horizon=1` | scheduler | header `X-Cron-Secret`; finalizes overdue sessions, extends schedules, sends reminders |

Errors return `400` with `{"ok": false, "code": "...", "message": "..."}`.

| Code | Meaning |
|---|---|
| `not_open` | attendance has not opened yet |
| `closed` | attendance has closed |
| `duplicate` | already checked in |
| `not_eligible` | student is not in a batch mapped to this session |
| `outside_geofence` | location is outside the center's radius |
| `low_accuracy` | GPS accuracy is too poor |
| `wrong_mode` | e.g. remote check-in on a physical-only session |
| `wrong_center` | the QR code belongs to another center |
| `device` | strict device binding rejected the device |
| `bad_token` | remote token invalid or expired |
| `bad_qr` | QR token invalid or expired |
| `qr_required` | GPS-only check-in attempted but the institute uses QR + GPS |
| `no_geofence` | GPS-only check-in, but the center has no GPS coordinates |

## CORS

Browsers may call the API cross-origin only from `CORS_ALLOWED_ORIGINS`. Use token auth cross-origin; cookies are never shared across origins.
