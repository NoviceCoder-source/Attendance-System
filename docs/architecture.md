# Architecture

## Principles

- **Modular monolith.** One Django project with one app per domain. There are no background workers, message brokers or caches beyond Django's local-memory cache.
- **Database-driven automation.** Every session occurrence stores its own attendance window, so "is attendance open?" is a simple indexed comparison with the current time.
- **Idempotent maintenance.** Generation and finalization can run any number of times from any trigger.
- **Server time is authoritative.** Client timestamps are never stored as attendance times.

## Data model

```
Tenant 1─1 TenantSettings
Tenant 1─* Center, Course, User, SessionCategory, Holiday …   (every table carries tenant_id)
Course 1─* Batch *─1 Center
Student *─* Batch           through BatchEnrollment (status, dates; one ACTIVE row per pair)
Student 1─* DeviceRegistry  (salted hash of a browser-generated id)

Session (definition: name, category, mode, trainer, rule overrides)
  *─* Batch  through SessionBatch
  *─* Center through SessionCenter
  1─* SessionSchedule   (recurrence rule + times)
        1─* SessionOccurrence  (concrete date/time, window, status, overrides)
              1─* SessionEligibility (student + original batch)  unique(occurrence, student)
              1─* SessionAttendance  (status, mode, times, minutes, flags)  unique(occurrence, student)
                    1─* AttendanceVerification (every attempt / evidence)
              1─* AttendanceCorrectionRequest
Notification, AuditLog (append-only)
```

Definition, schedule, occurrence and attendance are separate tables:

- Editing a schedule regenerates only **future, untouched** occurrences.
- Editing an occurrence (reschedule, cancel, substitute) sets `is_override`, so the series never overwrites it.
- `(schedule, slot_date)` is unique. `slot_date` stays stable when an occurrence is moved, which makes regeneration idempotent.

## Attendance lifecycle

1. **Generation.** `sync_schedule` creates occurrences up to the tenant's horizon (default 60 days). Windows are computed as `start − open_before` and `end + close_after`. Eligibility is built from active enrolments in all mapped batches, de-duplicated. A student in two mapped batches is attributed to the batch at the session's center, otherwise the lowest id. Holidays create cancelled occurrences.
2. **Enrolment changes.** Enrol, transfer, drop or status changes refresh eligibility of upcoming, unfinalized occurrences.
3. **Check-in.** Allowed from window open until the scheduled end.
   - **Physical:** the QR token is checked (HMAC, current slot plus one grace slot), then the center belongs to the occurrence, then eligibility. GPS must be present, its accuracy within limits and the position inside the geofence. The device is then evaluated (auto-register first, flag new or shared). Mock-location heuristics flag but don't block.
   - **GPS only** (institute setting `physical_check_in_method = GPS_ONLY`): no QR. The nearest of the session's centers is chosen and the same GPS, accuracy, geofence, device, eligibility and duplicate checks apply. A center without coordinates cannot be used this way. Records are stored with verification method `GPS`. Valid QR scans are still accepted.
   - **Remote:** a signed per-student-per-occurrence token from an authenticated page, then eligibility and the device check. Participation confirmations extend credited time. Without them, only one interval after the last confirmation is counted.
   - The status is provisional (Present or Late).
4. **Check-out.** Optional, until window close. It sets early departure and attended minutes.
5. **Finalization.** After `attendance_close_at`, `finalize_occurrence`:
   - takes a row lock (`SELECT … FOR UPDATE SKIP LOCKED` on PostgreSQL),
   - refreshes eligibility,
   - creates **Absent** rows for non-attendees,
   - computes minutes and status (Partial if below the minimum participation %, Late if after the grace period),
   - respects manual overrides and Excused,
   - marks the occurrence Completed.

   Re-running it does nothing.
6. **Corrections.** Student requests and staff overrides keep `original_status`. Every change writes an immutable `AuditLog` row with actor, reason and IP.

## Calculation

- **Minutes %** = Σ attended minutes / Σ scheduled minutes, excluding Excused.
- **Session %** = (Present + Late) / (records − Excused). Partial counts as not attended.
- The institute chooses which one is the headline figure (`calculation_policy`).
- Cancelled occurrences are never finalized, so they never enter the denominator.

## Tenant isolation

- `TenantMiddleware` sets `request.tenant`. For authenticated users it is always their own tenant and cannot be switched. Platform admins explicitly "enter" an institute.
- Every view queries through `Model.objects.filter(tenant=request.tenant)`, via the CRUD base classes or `get_object_or_404(...tenant=...)`.
- `TenantFormMixin` limits every foreign-key choice to the tenant (and the user's centers).
- Center managers are additionally limited to their assigned centers (`scoped_center_ids`).
- Tests in `tests/test_tenancy_permissions.py` cover cross-tenant URLs, forms, check-ins and reports.

## Security notes

- Passwords use Argon2 (PBKDF2 hashes from older installs still verify and are upgraded on login).
- CSRF on all forms and JSON posts. Secure, HttpOnly cookies in production. HSTS and SSL redirect are configurable.
- Rate limits: login per IP, attendance endpoints per user (cache based), DRF throttles on the API.
- QR tokens are HMAC-SHA256 signed and expire after 20 to 40 s. The classroom display link is a random secret per center and shows no student data.
- The public endpoints (`/healthz/`, `/display/<key>/`, `/api/v1/branding/<slug>/`) expose no student information.
- Excel exports neutralise formula injection.
- Admin-site attendance records are read-only. Changes go through the audited override workflow.
