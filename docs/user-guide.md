# User guide

## Platform Super Admin

- **Institutes:** create institutes (each with its first Institute Admin), edit branding, slug, subdomain and custom domain, and activate or deactivate them.
- **Manage:** opens an institute with full Institute Admin rights. Use **Exit** to leave it.
- `/django-admin/` gives low-level read access. Attendance rows are read-only there by design.

## Institute Admin

- **Institute → Branding:** logo, favicon, colours, contact details, login text, report footer, timezone.
- **Institute → Attendance settings:**
  - opening and closing offsets (default 30/30 min)
  - late grace period
  - minimum participation % (below this a session is *Partial*)
  - low-attendance threshold
  - calculation policy (minutes or sessions)
  - **classroom check-in method**: *QR code + GPS* (default, needs a classroom screen) or *GPS location only* (no screen; proves only that the student is near the center, so keep the geofence radius small and the accuracy limit strict)
  - QR rotation
  - GPS accuracy limit
  - device policy
  - remote confirmation interval
- **Staff & trainers:** create Center Managers (assign their centers), Coordinators and Trainers.
- **Audit log:** a read-only history of every change.
- Everything a Coordinator can do (below).

## Center Manager / Coordinator

- **Students:** register students (a temporary password is shown once; the student must replace it at first sign-in) or import a CSV (the import page lists the columns). Enrol students, transfer them between batches, end enrolments, and approve or revoke devices.
- **Courses and batches:** each student has one course. A batch has no course of its own, so it can mix students of different courses; course reports follow the student.
- **Centers:** set the GPS point and radius for each center. The center page also has the **Classroom QR display** link.
- **Sessions → New session:**
  1. Pick the category, mode (Physical, Remote or Hybrid), trainer, **one or more batches** and the centers.
  2. Add a schedule: once, daily, weekly, monthly or custom dates.
  3. Occurrences are generated automatically.
- **Occurrence page:**
  - reschedule, cancel or restore, or substitute the trainer, **for that occurrence only**
  - view the eligible list and live statuses
  - override a status (a reason is required, and the change is audited)
- **Holidays:** sessions on holidays are cancelled automatically and never count as absences.
- **Attendance → Exceptions:** flagged check-ins (shared device, suspicious GPS…). Accept or reject them.
- **Attendance → Correction requests:** approve or reject. Students are notified.
- **Reports:**
  - dashboard, management overview, students, centers and batches
  - filters: period, center, course, batch, category, trainer
  - Excel and PDF export

## Trainer

**Today** shows only your sessions, with live check-in counts (refreshed every 30 s), the roster, flagged students to verify (*Student is here* / *Not present*) and a *Report a discrepancy* form.

You never need to start a session, show a QR code manually or mark routine attendance.

## Student

1. Sign in on your institute's page with your Student ID. The first time, you are asked to replace your temporary password. Install it as an app via *Add to Home screen*.
2. **In class (GPS-only institutes):** tap **📍 In class: check in here** on the session and allow location.
   **In class (QR institutes):** tap **Scan QR** (or use the phone camera) and point it at the classroom screen. Allow location once and you're checked in. Tap **Check out** when leaving early (location must be on: check-out needs a GPS fix; checking out from outside the center is flagged).
3. **Remote:** tap **Join remotely → Check in remotely**, and keep the page open. Tap **I'm participating** when prompted. Unconfirmed time is not counted.
4. **History / Corrections:** see every session, and request a correction for the last 30 days if something is wrong.

Tips: use the same phone every time (it is your registered device), and allow precise location.
