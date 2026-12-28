"""Attendance engine.

Everything here is driven by the calendar: occurrences carry their own
attendance window (``attendance_open_at`` / ``attendance_close_at``), so no
trainer has to "start" anything. Overdue occurrences are finalized by
``reconcile_overdue`` which is idempotent and may be called from cron, from
the external scheduler endpoint, or opportunistically during requests.

Server timestamps are always authoritative; client clocks are never trusted.
"""
import logging
from dataclasses import dataclass
from datetime import timedelta

from django.core.cache import cache
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone

from apps.audit.services import log_action
from apps.notifications.models import Notification
from apps.notifications.services import notify, notify_many
from apps.scheduling.models import SessionEligibility, SessionOccurrence
from apps.scheduling.services import refresh_eligibility

from .devices import evaluate_device
from .geo import haversine_m, suspicious_location_reasons
from .models import (
    AttendanceCorrectionRequest, AttendanceMode, AttendanceStatus, AttendanceVerification, DeviceStatus, GpsStatus,
    SessionAttendance, VerificationMethod,
)

logger = logging.getLogger(__name__)


class AttendanceError(Exception):
    def __init__(self, message, code="invalid"):
        super().__init__(message)
        self.message = message
        self.code = code


@dataclass
class ClientContext:
    ip: str = None
    user_agent: str = ""
    device_id: str = ""


# ------------------------------------------------------------------ helpers


def _log(occurrence, student, event, ctx, attendance=None, success=True, message="", **evidence):
    return AttendanceVerification.objects.create(
        tenant_id=occurrence.tenant_id, occurrence=occurrence, student=student, attendance=attendance, event=event,
        ip_address=ctx.ip or None, user_agent=(ctx.user_agent or "")[:300], success=success, message=message[:300],
        **evidence,
    )


def _reject(occurrence, student, ctx, message, code="invalid", **evidence):
    _log(occurrence, student, AttendanceVerification.Event.REJECTED, ctx, success=False, message=message, **evidence)
    raise AttendanceError(message, code)


def get_eligibility(occurrence, student):
    eligibility = SessionEligibility.objects.filter(occurrence=occurrence, student=student).select_related("batch").first()
    if eligibility is None and occurrence.finalized_at is None:
        refresh_eligibility(occurrence)  # enrollment may have changed since generation
        eligibility = SessionEligibility.objects.filter(occurrence=occurrence, student=student).select_related("batch").first()
    return eligibility


def _same_tenant(occurrence, student):
    if occurrence.tenant_id != student.tenant_id:
        raise AttendanceError("Session not found.", "not_found")


def _check_common(occurrence, student, ctx, now):
    _same_tenant(occurrence, student)
    if occurrence.status == SessionOccurrence.Status.CANCELLED:
        _reject(occurrence, student, ctx, "This session has been cancelled.", "cancelled")
    if not occurrence.can_check_in(now):
        if now < occurrence.attendance_open_at:
            local = timezone.localtime(occurrence.attendance_open_at)
            _reject(occurrence, student, ctx, f"Attendance opens at {local:%H:%M}.", "not_open")
        _reject(occurrence, student, ctx, "Check-in for this session has closed.", "closed")
    eligibility = get_eligibility(occurrence, student)
    if eligibility is None:
        _reject(occurrence, student, ctx, "You are not enrolled in a batch assigned to this session.", "not_eligible")
    if SessionAttendance.objects.filter(occurrence=occurrence, student=student).exists():
        _reject(occurrence, student, ctx, "You have already checked in for this session.", "duplicate")
    return eligibility


def _shared_device_in_occurrence(occurrence, student, device_hash):
    if not device_hash:
        return None
    return (
        AttendanceVerification.objects.filter(
            occurrence=occurrence, device_hash=device_hash, success=True, event=AttendanceVerification.Event.CHECK_IN
        )
        .exclude(student=student)
        .select_related("attendance")
        .first()
    )


def provisional_status(occurrence, check_in_at):
    grace = occurrence.session.rule("late_grace_minutes")
    return AttendanceStatus.LATE if check_in_at > occurrence.start_at + timedelta(minutes=grace) else AttendanceStatus.PRESENT


def _create_attendance(occurrence, student, eligibility, ctx, **fields):
    try:
        with transaction.atomic():
            return SessionAttendance.objects.create(
                tenant_id=occurrence.tenant_id, occurrence=occurrence, student=student, batch=eligibility.batch,
                scheduled_minutes=occurrence.duration_minutes, **fields,
            )
    except IntegrityError:
        # Lost a race with a parallel request from the same student: the DB constraint wins.
        _reject(occurrence, student, ctx, "You have already checked in for this session.", "duplicate")


# ------------------------------------------------------------------ check-in / out


def physical_check_in(student, occurrence, center, latitude, longitude, accuracy, ctx, now=None, client_mock_flag=False,
                      method=VerificationMethod.QR_GPS):
    """Classroom check-in. ``method`` is QR_GPS (a valid classroom QR was scanned)
    or GPS (institute uses GPS-only check-in; see :func:`gps_check_in`)."""
    now = now or timezone.now()
    _same_tenant(occurrence, student)
    if center.tenant_id != student.tenant_id:
        raise AttendanceError("Session not found.", "not_found")
    policy = student.tenant.settings
    gps_only = method == VerificationMethod.GPS
    evidence = {"center": center, "qr_valid": not gps_only}
    if not occurrence.allows_physical:
        _reject(occurrence, student, ctx, "This session is remote-only. Use remote check-in.", "wrong_mode", **evidence)
    if not occurrence.session.session_centers.filter(center=center).exists():
        _reject(occurrence, student, ctx, "This QR code belongs to another center.", "wrong_center", **evidence)
    eligibility = _check_common(occurrence, student, ctx, now)

    if latitude is None or longitude is None:
        _reject(occurrence, student, ctx, "Location is required for classroom check-in. Allow location access and retry.",
                "no_location", **evidence)
    evidence.update(latitude=round(float(latitude), 6), longitude=round(float(longitude), 6), accuracy_m=accuracy)
    if accuracy is not None and accuracy > policy.gps_max_accuracy_m:
        _reject(occurrence, student, ctx,
                f"Your location is too imprecise ({accuracy:.0f} m). Move near a window or enable precise location and retry.",
                "low_accuracy", **evidence)

    flags = []
    if center.has_geofence:
        distance = haversine_m(latitude, longitude, center.latitude, center.longitude)
        evidence["distance_m"] = round(distance, 1)
        if distance > center.geofence_radius_m:
            _reject(occurrence, student, ctx,
                    f"You appear to be {distance:.0f} m from {center.name}. You must be inside the center to check in.",
                    "outside_geofence", **evidence)
        gps_status = GpsStatus.VERIFIED
        suspicious = suspicious_location_reasons(latitude, longitude, accuracy, center)
        if client_mock_flag:
            suspicious.append("Device reported a mock location")
        if suspicious:
            gps_status = GpsStatus.SUSPICIOUS
            flags += suspicious
    elif gps_only:
        # Without a QR the geofence is the only proof of presence: never accept unverified.
        _reject(occurrence, student, ctx, f"{center.name} has no GPS location set up. Ask the institute to configure it.",
                "no_geofence", **evidence)
    else:
        gps_status = GpsStatus.NOT_CONFIGURED
        flags.append("Center has no GPS coordinates configured")

    device_status, device_hash, device_flags = evaluate_device(student, ctx.device_id, ctx.user_agent)
    evidence["device_hash"] = device_hash
    if policy.strict_device_binding and device_status != DeviceStatus.VERIFIED:
        _reject(occurrence, student, ctx, "Please check in from your registered device.", "device", **evidence)
    flags += device_flags
    other = _shared_device_in_occurrence(occurrence, student, device_hash)
    if other:
        flags.append("Same device already used for another student's check-in in this session")

    attendance = _create_attendance(
        occurrence, student, eligibility, ctx,
        center=center, status=provisional_status(occurrence, now), mode=AttendanceMode.PHYSICAL,
        verification_method=method, gps_status=gps_status, device_status=device_status,
        check_in_at=now, is_flagged=bool(flags), flag_reasons=flags,
    )
    _log(occurrence, student, AttendanceVerification.Event.CHECK_IN, ctx, attendance=attendance, **evidence)
    if other and other.attendance:
        other.attendance.add_flag("Same device later used for another student's check-in")
        other.attendance.save(update_fields=["is_flagged", "flag_reasons", "updated_at"])
    return attendance


def gps_check_in(student, occurrence, latitude, longitude, accuracy, ctx, now=None, client_mock_flag=False):
    """Classroom check-in without a QR code, for institutes whose
    ``physical_check_in_method`` is GPS_ONLY. The center is the nearest of the
    session's centers; all the usual GPS, device, eligibility and duplicate
    checks then apply via :func:`physical_check_in`."""
    from apps.tenants.models import TenantSettings

    _same_tenant(occurrence, student)
    if student.tenant.settings.physical_check_in_method != TenantSettings.PhysicalCheckInMethod.GPS_ONLY:
        raise AttendanceError("Scan the classroom QR code to check in.", "qr_required")
    if not occurrence.allows_physical:
        raise AttendanceError("This session is remote-only. Use remote check-in.", "wrong_mode")
    centers = [sc.center for sc in occurrence.session.session_centers.select_related("center")]
    if not centers:
        raise AttendanceError("This session has no center assigned.", "no_geofence")
    center = centers[0]
    if latitude is not None and longitude is not None:
        located = [c for c in centers if c.has_geofence]
        if located:
            center = min(located, key=lambda c: haversine_m(latitude, longitude, c.latitude, c.longitude))
    return physical_check_in(student, occurrence, center, latitude, longitude, accuracy, ctx, now=now,
                             client_mock_flag=client_mock_flag, method=VerificationMethod.GPS)


def remote_check_in(student, occurrence, ctx, now=None):
    now = now or timezone.now()
    _same_tenant(occurrence, student)
    policy = student.tenant.settings
    if not occurrence.allows_remote:
        _reject(occurrence, student, ctx, "This is an in-classroom session. Scan the QR code at the center.", "wrong_mode")
    eligibility = _check_common(occurrence, student, ctx, now)
    device_status, device_hash, flags = evaluate_device(student, ctx.device_id, ctx.user_agent)
    if policy.strict_device_binding and device_status != DeviceStatus.VERIFIED:
        _reject(occurrence, student, ctx, "Please check in from your registered device.", "device", device_hash=device_hash)
    if _shared_device_in_occurrence(occurrence, student, device_hash):
        flags.append("Same device already used for another student's check-in in this session")
    attendance = _create_attendance(
        occurrence, student, eligibility, ctx,
        status=provisional_status(occurrence, now), mode=AttendanceMode.REMOTE,
        verification_method=VerificationMethod.REMOTE_TOKEN, gps_status=GpsStatus.NOT_REQUIRED,
        device_status=device_status, check_in_at=now, last_participation_at=now,
        is_flagged=bool(flags), flag_reasons=flags,
    )
    _log(occurrence, student, AttendanceVerification.Event.CHECK_IN, ctx, attendance=attendance, device_hash=device_hash)
    return attendance


def _open_attendance(occurrence, student):
    _same_tenant(occurrence, student)
    attendance = SessionAttendance.objects.filter(occurrence=occurrence, student=student).first()
    if attendance is None or attendance.check_in_at is None:
        raise AttendanceError("You have not checked in for this session.", "not_checked_in")
    if attendance.check_out_at is not None:
        raise AttendanceError("You have already checked out.", "checked_out")
    if attendance.finalized:
        raise AttendanceError("Attendance for this session is closed.", "closed")
    return attendance


def participation_ping(student, occurrence, ctx, now=None):
    """Remote students periodically confirm they are actively participating."""
    now = now or timezone.now()
    attendance = _open_attendance(occurrence, student)
    if attendance.mode != AttendanceMode.REMOTE:
        raise AttendanceError("Participation confirmation is only for remote attendance.", "wrong_mode")
    if now > occurrence.end_at:
        raise AttendanceError("The session has ended. Please check out.", "ended")
    interval = timedelta(minutes=student.tenant.settings.remote_ping_interval_minutes)
    if attendance.last_participation_at and now - attendance.last_participation_at < interval / 3:
        return attendance  # too soon: nothing to record, not an error
    device_status, device_hash, _ = evaluate_device(student, ctx.device_id, ctx.user_agent)
    first_device = (
        AttendanceVerification.objects.filter(attendance=attendance, event=AttendanceVerification.Event.CHECK_IN)
        .values_list("device_hash", flat=True).first()
    )
    if first_device and device_hash and device_hash != first_device:
        attendance.add_flag("Participation confirmed from a different device than check-in")
    attendance.last_participation_at = now
    attendance.participation_confirmations += 1
    attendance.save(update_fields=["last_participation_at", "participation_confirmations", "is_flagged", "flag_reasons", "updated_at"])
    _log(occurrence, student, AttendanceVerification.Event.PARTICIPATION, ctx, attendance=attendance, device_hash=device_hash)
    return attendance


def check_out(student, occurrence, ctx, latitude=None, longitude=None, accuracy=None, now=None):
    now = now or timezone.now()
    attendance = _open_attendance(occurrence, student)
    if now > occurrence.attendance_close_at:
        raise AttendanceError("Attendance for this session is closed.", "closed")
    evidence = {}
    if attendance.mode == AttendanceMode.PHYSICAL:
        # Classroom check-out needs a GPS fix, like check-in. Leaving the center
        # is not rejected: it is flagged and the earlier check-out time counts,
        # which credits fewer minutes than not checking out at all.
        center = attendance.center
        evidence = {"center": center} if center else {}
        if latitude is None or longitude is None:
            _reject(occurrence, student, ctx, "Location is required to check out. Allow location access and retry.",
                    "no_location", **evidence)
        evidence.update(latitude=round(float(latitude), 6), longitude=round(float(longitude), 6), accuracy_m=accuracy)
        max_accuracy = student.tenant.settings.gps_max_accuracy_m
        if accuracy is not None and accuracy > max_accuracy:
            _reject(occurrence, student, ctx,
                    f"Your location is too imprecise ({accuracy:.0f} m). Move near a window or enable precise location and retry.",
                    "low_accuracy", **evidence)
        if center and center.has_geofence:
            distance = haversine_m(latitude, longitude, center.latitude, center.longitude)
            evidence["distance_m"] = round(distance, 1)
            if distance > center.geofence_radius_m + (accuracy or 0):
                attendance.add_flag("Checked out from outside the center")
    attendance.check_out_at = now
    grace = occurrence.session.rule("late_grace_minutes")
    attendance.early_departure = now < occurrence.end_at - timedelta(minutes=grace)
    if attendance.mode == AttendanceMode.REMOTE:
        attendance.last_participation_at = now
    attendance.attended_minutes = compute_minutes(attendance, occurrence)
    attendance.save()
    _log(occurrence, student, AttendanceVerification.Event.CHECK_OUT, ctx, attendance=attendance, **evidence)
    return attendance


# ------------------------------------------------------------------ calculation


def compute_minutes(attendance, occurrence, policy=None):
    """Minutes actually attended, clipped to the scheduled session time."""
    if attendance.check_in_at is None:
        return 0
    policy = policy or occurrence.tenant.settings
    start = max(attendance.check_in_at, occurrence.start_at)
    if attendance.mode == AttendanceMode.REMOTE:
        if attendance.check_out_at:
            end = attendance.check_out_at
        else:
            # Without a check-out, credit only up to one interval after the last confirmation.
            last = attendance.last_participation_at or attendance.check_in_at
            end = last + timedelta(minutes=policy.remote_ping_interval_minutes)
    else:
        if attendance.check_out_at:
            end = attendance.check_out_at
        else:
            end = occurrence.end_at if policy.assume_checkout_at_session_end else start
    end = min(end, occurrence.end_at)
    return max(0, int((end - start).total_seconds() // 60))


def compute_status(attendance, occurrence, minutes, policy=None):
    if attendance.check_in_at is None:
        return AttendanceStatus.ABSENT
    policy = policy or occurrence.tenant.settings
    scheduled = occurrence.duration_minutes
    share = (minutes * 100 / scheduled) if scheduled else 100
    if share < policy.min_participation_percent:
        return AttendanceStatus.PARTIAL
    return provisional_status(occurrence, attendance.check_in_at)


# ------------------------------------------------------------------ finalization


def finalize_occurrence(occurrence_id, now=None):
    """Close one occurrence: compute final statuses and mark non-attendees absent.

    Idempotent: a finalized or cancelled occurrence is skipped, and concurrent
    callers are serialised by a row lock (PostgreSQL) so work happens once.
    Returns the number of absentees created, or None when skipped.
    """
    now = now or timezone.now()
    absent_users = []
    with transaction.atomic():
        occ = (
            SessionOccurrence.objects.select_for_update(skip_locked=True)
            .filter(pk=occurrence_id, finalized_at__isnull=True, status=SessionOccurrence.Status.SCHEDULED)
            .select_related("session", "tenant")
            .first()
        )
        if occ is None:
            return None
        refresh_eligibility(occ)
        policy = occ.tenant.settings
        attendance = {a.student_id: a for a in occ.attendances.all()}
        to_create, to_update = [], []
        for eligibility in occ.eligibilities.select_related("student__user"):
            record = attendance.pop(eligibility.student_id, None)
            if record is None:
                to_create.append(SessionAttendance(
                    tenant_id=occ.tenant_id, occurrence=occ, student=eligibility.student, batch_id=eligibility.batch_id,
                    status=AttendanceStatus.ABSENT, original_status=AttendanceStatus.ABSENT, mode=AttendanceMode.NONE,
                    verification_method=VerificationMethod.AUTO, scheduled_minutes=occ.duration_minutes, finalized=True,
                ))
                absent_users.append(eligibility.student.user)
            else:
                to_update.append(record)
        to_update.extend(attendance.values())  # records of students no longer eligible stay as they are
        for record in to_update:
            record.scheduled_minutes = occ.duration_minutes
            if not record.manually_overridden and record.status != AttendanceStatus.EXCUSED:
                record.attended_minutes = compute_minutes(record, occ, policy)
                record.status = compute_status(record, occ, record.attended_minutes, policy)
                record.original_status = record.status
                if record.check_out_at:
                    grace = occ.session.rule("late_grace_minutes")
                    record.early_departure = record.check_out_at < occ.end_at - timedelta(minutes=grace)
            record.finalized = True
        SessionAttendance.objects.bulk_create(to_create, ignore_conflicts=True)
        SessionAttendance.objects.bulk_update(
            to_update, ["scheduled_minutes", "attended_minutes", "status", "original_status", "early_departure", "finalized"]
        )
        occ.finalized_at = now
        occ.status = SessionOccurrence.Status.COMPLETED
        occ.save(update_fields=["finalized_at", "status", "updated_at"])
        log_action(None, "finalize", occ, changes={"absent": len(to_create), "attended": len(to_update)})

        if absent_users:
            local = timezone.localtime(occ.start_at, occ.session.primary_timezone())
            title = f"Marked absent: {occ.session.name}"
            message = f"You were marked absent for {occ.session.name} on {local:%a %d %b %H:%M}. " \
                      f"If this is wrong, submit a correction request."
            transaction.on_commit(lambda: _absence_notifications(absent_users, title, message, occ.tenant, policy.email_absence_alerts))
    return len(to_create)


def _absence_notifications(users, title, message, tenant, email):
    if email:
        for user in users:
            notify(user, Notification.Kind.ABSENCE, title, message, link="/attendance/my/", tenant=tenant, email=True)
    else:
        notify_many(users, Notification.Kind.ABSENCE, title, message, link="/attendance/my/", tenant=tenant)


def overdue_occurrences(now=None):
    now = now or timezone.now()
    return SessionOccurrence.objects.filter(
        status=SessionOccurrence.Status.SCHEDULED, finalized_at__isnull=True, attendance_close_at__lt=now
    ).order_by("attendance_close_at")


def reconcile_overdue(now=None, limit=500):
    """Finalize every occurrence whose attendance window has closed. Returns count finalized."""
    now = now or timezone.now()
    done = 0
    for occ_id in list(overdue_occurrences(now).values_list("id", flat=True)[:limit]):
        try:
            if finalize_occurrence(occ_id, now) is not None:
                done += 1
        except Exception:  # keep going; one bad occurrence must not block the rest
            logger.exception("Failed to finalize occurrence %s", occ_id)
    return done


def maybe_reconcile(interval_seconds, limit=25):
    """Opportunistic reconciliation, at most once per interval per worker cache."""
    if not cache.add("attendance:reconcile-lock", 1, interval_seconds):
        return 0
    try:
        return reconcile_overdue(limit=limit)
    except Exception:  # pragma: no cover
        logger.exception("Opportunistic reconciliation failed")
        return 0


# ------------------------------------------------------------------ reminders / alerts


def send_session_reminders(now=None):
    now = now or timezone.now()
    count = 0
    candidates = SessionOccurrence.objects.filter(
        status=SessionOccurrence.Status.SCHEDULED, reminder_sent_at__isnull=True,
        start_at__gt=now, start_at__lte=now + timedelta(hours=48),
    ).select_related("session", "tenant")
    for occ in candidates:
        if occ.start_at > now + timedelta(hours=occ.tenant.settings.reminder_hours_before):
            continue
        users = [e.student.user for e in occ.eligibilities.select_related("student__user")]
        local = timezone.localtime(occ.start_at, occ.session.primary_timezone())
        notify_many(users, Notification.Kind.UPCOMING, f"Upcoming: {occ.session.name}",
                    f"{local:%a %d %b, %H:%M} ({occ.get_delivery_mode_display()})", link="/attendance/my/", tenant=occ.tenant)
        SessionOccurrence.objects.filter(pk=occ.pk).update(reminder_sent_at=now)
        count += 1
    return count


def send_low_attendance_alerts(now=None):
    """Weekly nudge to students below the institute threshold (last 30 days)."""
    from apps.reports.services import student_rows
    from apps.tenants.models import Tenant

    now = now or timezone.now()
    sent = 0
    for tenant in Tenant.objects.filter(is_active=True):
        threshold = tenant.settings.min_attendance_percent
        since = now - timedelta(days=7)
        recently_alerted = set(Notification.objects.filter(
            tenant=tenant, kind=Notification.Kind.LOW_ATTENDANCE, created_at__gte=since
        ).values_list("recipient_id", flat=True))
        rows = student_rows(tenant, start=(now - timedelta(days=30)).date(), end=now.date())
        low = [r for r in rows if r["percent"] is not None and r["percent"] < threshold]
        from apps.academics.models import Student

        students = Student.objects.filter(id__in=[r["student_id"] for r in low]).select_related("user")
        by_id = {s.id: s for s in students}
        for row in low:
            student = by_id.get(row["student_id"])
            if student and student.user_id not in recently_alerted:
                notify(student.user, Notification.Kind.LOW_ATTENDANCE, "Your attendance is below the required level",
                       f"Your attendance over the last 30 days is {row['percent']:.0f}% (required {threshold}%).",
                       link="/attendance/my/", tenant=tenant)
                sent += 1
    return sent


# ------------------------------------------------------------------ corrections / overrides


@transaction.atomic
def override_attendance(occurrence, student, new_status, actor, reason, request=None):
    """Authorised manual change. Keeps the original system status and audits the change."""
    if not reason:
        raise AttendanceError("A reason is required for manual changes.")
    eligibility = SessionEligibility.objects.filter(occurrence=occurrence, student=student).first()
    attendance = SessionAttendance.objects.select_for_update().filter(occurrence=occurrence, student=student).first()
    if attendance is None:
        attendance = SessionAttendance(
            tenant_id=occurrence.tenant_id, occurrence=occurrence, student=student,
            batch_id=eligibility.batch_id if eligibility else None, scheduled_minutes=occurrence.duration_minutes,
            original_status=AttendanceStatus.ABSENT, finalized=occurrence.finalized_at is not None,
        )
    before = attendance.status or None
    if not attendance.original_status:
        attendance.original_status = attendance.status or AttendanceStatus.ABSENT
    attendance.status = new_status
    attendance.manually_overridden = True
    attendance.scheduled_minutes = occurrence.duration_minutes
    if new_status == AttendanceStatus.ABSENT:
        attendance.attended_minutes = 0
    elif new_status in (AttendanceStatus.PRESENT, AttendanceStatus.LATE):
        attendance.attended_minutes = max(attendance.attended_minutes, occurrence.duration_minutes)
    if attendance.mode == AttendanceMode.NONE and new_status not in (AttendanceStatus.ABSENT, AttendanceStatus.EXCUSED):
        attendance.verification_method = VerificationMethod.MANUAL
    attendance.save()
    log_action(request, "attendance_override", attendance, actor=actor, tenant=occurrence.tenant,
               changes={"from": before, "to": new_status, "student": student.student_code}, reason=reason)
    return attendance


def review_correction(correction, actor, approve, note="", request=None):
    if correction.status != AttendanceCorrectionRequest.Status.PENDING:
        raise AttendanceError("This request has already been reviewed.")
    with transaction.atomic():
        if approve:
            attendance = override_attendance(
                correction.occurrence, correction.student, correction.requested_status, actor,
                reason=f"Correction #{correction.pk}: {correction.reason}" + (f" | Reviewer: {note}" if note else ""),
                request=request,
            )
            correction.attendance = attendance
        correction.status = AttendanceCorrectionRequest.Status.APPROVED if approve else AttendanceCorrectionRequest.Status.REJECTED
        correction.reviewed_by = actor
        correction.reviewed_at = timezone.now()
        correction.review_note = note[:300]
        correction.save()
        log_action(request, "correction_" + ("approved" if approve else "rejected"), correction, actor=actor, reason=note)
    verdict = "approved" if approve else "rejected"
    notify(correction.student.user, Notification.Kind.CORRECTION, f"Correction request {verdict}",
           f"{correction.occurrence.session.name}: {note or 'No comment.'}", link="/attendance/my/corrections/",
           tenant=correction.tenant, email=True)
    return correction


def trainer_review(attendance, actor, approve, note="", request=None):
    """Trainer confirms or rejects a flagged attendance record."""
    with transaction.atomic():
        attendance.trainer_verified = approve
        attendance.verified_by = actor
        attendance.save(update_fields=["trainer_verified", "verified_by", "updated_at"])
        AttendanceVerification.objects.create(
            tenant_id=attendance.tenant_id, occurrence=attendance.occurrence, student=attendance.student,
            attendance=attendance, event=AttendanceVerification.Event.TRAINER_REVIEW, success=approve,
            message=(note or ("Confirmed by trainer" if approve else "Rejected by trainer"))[:300],
        )
        if not approve:
            override_attendance(attendance.occurrence, attendance.student, AttendanceStatus.ABSENT, actor,
                                reason=f"Rejected by trainer after verification. {note}".strip(), request=request)
        else:
            log_action(request, "trainer_verified", attendance, actor=actor, reason=note)
    return attendance


def live_counts(occurrence_ids):
    """{occurrence_id: {eligible, checked_in, flagged}} in two aggregate queries."""
    from django.db.models import Count

    result = {oid: {"eligible": 0, "checked_in": 0, "flagged": 0} for oid in occurrence_ids}
    for row in SessionEligibility.objects.filter(occurrence_id__in=occurrence_ids).values("occurrence_id").annotate(n=Count("id")):
        result[row["occurrence_id"]]["eligible"] = row["n"]
    rows = (
        SessionAttendance.objects.filter(occurrence_id__in=occurrence_ids, check_in_at__isnull=False)
        .values("occurrence_id")
        .annotate(n=Count("id"), flagged=Count("id", filter=Q(is_flagged=True, trainer_verified__isnull=True)))
    )
    for row in rows:
        result[row["occurrence_id"]]["checked_in"] = row["n"]
        result[row["occurrence_id"]]["flagged"] = row["flagged"]
    return result
