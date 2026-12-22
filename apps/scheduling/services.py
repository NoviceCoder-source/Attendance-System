"""Session scheduling engine.

* Occurrences are generated from schedules up to a rolling horizon.
* Generation is idempotent: (schedule, slot_date) is unique, re-running only
  fills gaps and updates untouched future occurrences.
* Occurrences edited one-by-one (``is_override``) are never touched by
  schedule regeneration.
* Eligibility (who is expected) is derived from active enrollments in the
  session's batches, deduplicated, with the student's batch recorded.
"""
import logging
from datetime import timedelta

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from apps.academics.models import BatchEnrollment, Student
from apps.audit.services import log_action
from apps.notifications.models import Notification
from apps.notifications.services import notify_many

from .models import Holiday, Session, SessionBatch, SessionEligibility, SessionOccurrence, SessionSchedule, aware

logger = logging.getLogger(__name__)


# ------------------------------------------------------------------ eligibility


def refresh_eligibility(occurrence):
    """Make the occurrence's eligibility list match current active enrollments.

    Students already holding an attendance record are never removed.
    Returns (added, removed).
    """
    session_center_ids = set(occurrence.session.session_centers.values_list("center_id", flat=True))
    batch_ids = list(SessionBatch.objects.filter(session_id=occurrence.session_id).values_list("batch_id", flat=True))
    enrollments = (
        BatchEnrollment.objects.filter(
            batch_id__in=batch_ids, status=BatchEnrollment.Status.ACTIVE, student__status=Student.Status.ACTIVE
        )
        .select_related("batch")
        .order_by("student_id", "batch_id")
    )
    desired = {}
    for enrollment in enrollments:
        current = desired.get(enrollment.student_id)
        # Prefer a batch located at one of the session's centers, then the lowest batch id.
        if current is None or (current.center_id not in session_center_ids and enrollment.batch.center_id in session_center_ids):
            desired[enrollment.student_id] = enrollment.batch

    existing = {e.student_id: e for e in occurrence.eligibilities.all()}
    to_add = [
        SessionEligibility(tenant_id=occurrence.tenant_id, occurrence=occurrence, student_id=sid, batch=batch)
        for sid, batch in desired.items() if sid not in existing
    ]
    SessionEligibility.objects.bulk_create(to_add, ignore_conflicts=True)

    stale = [sid for sid in existing if sid not in desired]
    removed = 0
    if stale:
        with_attendance = set(occurrence.attendances.filter(student_id__in=stale).values_list("student_id", flat=True))
        drop = [sid for sid in stale if sid not in with_attendance]
        removed, _ = occurrence.eligibilities.filter(student_id__in=drop).delete()

    # Keep batch attribution current (e.g. after a transfer) for students without attendance yet.
    for sid, eligibility in existing.items():
        batch = desired.get(sid)
        if batch is not None and eligibility.batch_id != batch.id:
            eligibility.batch = batch
            eligibility.save(update_fields=["batch"])
    return len(to_add), removed


def upcoming_unfinalized(qs, now=None):
    now = now or timezone.now()
    return qs.filter(status=SessionOccurrence.Status.SCHEDULED, finalized_at__isnull=True, attendance_close_at__gte=now)


def refresh_upcoming_for_batches(batch_ids):
    session_ids = SessionBatch.objects.filter(batch_id__in=batch_ids).values_list("session_id", flat=True)
    for occurrence in upcoming_unfinalized(SessionOccurrence.objects.filter(session_id__in=session_ids)).select_related("session"):
        refresh_eligibility(occurrence)


def refresh_upcoming_for_session(session):
    for occurrence in upcoming_unfinalized(session.occurrences.all()).select_related("session"):
        refresh_eligibility(occurrence)


# ------------------------------------------------------------------ generation


def holiday_lookup(tenant, center_ids, first, last):
    """Map date -> holiday name for tenant-wide holidays or holidays at any of ``center_ids``."""
    holidays = Holiday.objects.filter(tenant=tenant, date__range=(first, last)).filter(
        Q(center__isnull=True) | Q(center_id__in=center_ids)
    )
    return {h.date: h.name for h in holidays}


def sync_schedule(schedule, now=None, horizon_days=None):
    """Create/update/remove future occurrences so they match the schedule.

    Returns a dict with counts. Safe to call any number of times.
    """
    now = now or timezone.now()
    session = schedule.session
    tenant = session.tenant
    tz = session.primary_timezone()
    today = now.astimezone(tz).date()
    horizon = today + timedelta(days=horizon_days or tenant.settings.occurrence_horizon_days)
    counts = {"created": 0, "updated": 0, "deleted": 0}

    active = schedule.is_active and session.status == Session.Status.ACTIVE
    target_dates = set(schedule.dates_between(today, horizon)) if active else set()
    center_ids = list(session.session_centers.values_list("center_id", flat=True))
    holidays = holiday_lookup(tenant, center_ids, today, horizon) if schedule.skip_holidays else {}

    existing = {o.slot_date: o for o in schedule.occurrences.filter(slot_date__gte=today)}
    touched = []
    with transaction.atomic():
        for day in sorted(target_dates):
            start_at = aware(day, schedule.start_time, tz)
            end_at = aware(day, schedule.end_time, tz)
            occ = existing.get(day)
            if occ is None:
                occ = SessionOccurrence(
                    tenant=tenant, session=session, schedule=schedule, slot_date=day,
                    start_at=start_at, end_at=end_at, trainer=session.trainer, delivery_mode=session.delivery_mode,
                )
                if day in holidays:
                    occ.status = SessionOccurrence.Status.CANCELLED
                    occ.cancel_reason = f"Holiday: {holidays[day]}"
                occ.compute_windows()
                occ.save()
                counts["created"] += 1
                touched.append(occ)
            elif not occ.is_override and occ.finalized_at is None and occ.start_at > now:
                occ.start_at, occ.end_at = start_at, end_at
                occ.trainer = session.trainer
                occ.delivery_mode = session.delivery_mode
                if day in holidays and occ.status == SessionOccurrence.Status.SCHEDULED:
                    occ.status = SessionOccurrence.Status.CANCELLED
                    occ.cancel_reason = f"Holiday: {holidays[day]}"
                occ.compute_windows()
                occ.save()
                counts["updated"] += 1
                touched.append(occ)

        for day, occ in existing.items():
            if day in target_dates or occ.is_override or occ.start_at <= now:
                continue
            if occ.attendances.exists():
                continue
            occ.delete()
            counts["deleted"] += 1

    for occ in touched:
        if occ.status == SessionOccurrence.Status.SCHEDULED:
            refresh_eligibility(occ)
    return counts


def sync_session(session, now=None):
    totals = {"created": 0, "updated": 0, "deleted": 0}
    for schedule in session.schedules.all():
        for key, value in sync_schedule(schedule, now=now).items():
            totals[key] += value
    return totals


def ensure_horizon(now=None, tenant=None):
    """Extend every active schedule up to its tenant's horizon (daily job)."""
    qs = SessionSchedule.objects.filter(is_active=True, session__status=Session.Status.ACTIVE).select_related(
        "session__tenant", "session__trainer"
    )
    if tenant is not None:
        qs = qs.filter(tenant=tenant)
    now = now or timezone.now()
    today = now.date()
    created = 0
    for schedule in qs.filter(Q(end_date__isnull=True) | Q(end_date__gte=today - timedelta(days=1))):
        created += sync_schedule(schedule, now=now)["created"]
    return created


# ------------------------------------------------------------------ one-off changes


def _notify_students(occurrence, kind, title, message):
    users = [e.student.user for e in occurrence.eligibilities.select_related("student__user")]
    transaction.on_commit(lambda: notify_many(users, kind, title, message, tenant=occurrence.tenant))


@transaction.atomic
def reschedule_occurrence(occurrence, new_start, new_end, request=None, reason=""):
    if new_end <= new_start:
        raise ValueError("End must be after start.")
    if occurrence.finalized_at:
        raise ValueError("Attendance for this session is already finalized.")
    old = occurrence.start_at
    if occurrence.original_start_at is None:
        occurrence.original_start_at = old
    occurrence.start_at, occurrence.end_at = new_start, new_end
    occurrence.is_override = True
    occurrence.compute_windows()
    occurrence.note = reason[:300]
    occurrence.save()
    refresh_eligibility(occurrence)
    log_action(request, "reschedule", occurrence, changes={"from": old.isoformat(), "to": new_start.isoformat()}, reason=reason)
    local = timezone.localtime(new_start)
    _notify_students(occurrence, Notification.Kind.RESCHEDULED, f"{occurrence.session.name} rescheduled",
                     f"New time: {local:%a %d %b, %H:%M}. {reason}".strip())
    return occurrence


@transaction.atomic
def cancel_occurrence(occurrence, request=None, reason=""):
    if occurrence.finalized_at:
        raise ValueError("Attendance for this session is already finalized.")
    occurrence.status = SessionOccurrence.Status.CANCELLED
    occurrence.cancel_reason = reason[:200] or "Cancelled"
    occurrence.is_override = True
    occurrence.save(update_fields=["status", "cancel_reason", "is_override", "updated_at"])
    log_action(request, "cancel", occurrence, reason=reason)
    local = timezone.localtime(occurrence.start_at)
    _notify_students(occurrence, Notification.Kind.CANCELLED, f"{occurrence.session.name} cancelled",
                     f"The session on {local:%a %d %b, %H:%M} is cancelled. {reason}".strip())
    return occurrence


@transaction.atomic
def restore_occurrence(occurrence, request=None):
    occurrence.status = SessionOccurrence.Status.SCHEDULED
    occurrence.cancel_reason = ""
    occurrence.save(update_fields=["status", "cancel_reason", "updated_at"])
    refresh_eligibility(occurrence)
    log_action(request, "restore", occurrence)
    return occurrence


@transaction.atomic
def substitute_trainer(occurrence, trainer, request=None, reason=""):
    old = occurrence.trainer
    occurrence.trainer = trainer
    occurrence.is_override = True
    occurrence.save(update_fields=["trainer", "is_override", "updated_at"])
    log_action(request, "substitute_trainer", occurrence,
               changes={"from": str(old) if old else None, "to": str(trainer) if trainer else None}, reason=reason)
    return occurrence


def apply_holiday(holiday, request=None):
    """Cancel scheduled, unfinalized occurrences that fall on a newly added holiday."""
    qs = SessionOccurrence.objects.filter(
        tenant=holiday.tenant, slot_date=holiday.date, status=SessionOccurrence.Status.SCHEDULED,
        finalized_at__isnull=True, schedule__skip_holidays=True,
    )
    if holiday.center_id:
        qs = qs.filter(session__session_centers__center_id=holiday.center_id)
    count = 0
    for occurrence in qs.select_related("session").distinct():
        cancel_occurrence(occurrence, request=request, reason=f"Holiday: {holiday.name}")
        count += 1
    return count
