"""Enrollment operations. Every change refreshes eligibility of upcoming sessions."""
from django.db import transaction
from django.utils import timezone

from apps.audit.services import log_action

from .models import BatchEnrollment


def _refresh(batch_ids):
    from apps.scheduling.services import refresh_upcoming_for_batches

    transaction.on_commit(lambda: refresh_upcoming_for_batches(batch_ids))


@transaction.atomic
def enroll(student, batch, request=None, note=""):
    enrollment, created = BatchEnrollment.objects.get_or_create(
        student=student, batch=batch, status=BatchEnrollment.Status.ACTIVE,
        defaults={"tenant": student.tenant, "note": note},
    )
    if created:
        log_action(request, "enroll", enrollment, changes={"batch": batch.code})
        _refresh([batch.id])
    return enrollment


@transaction.atomic
def end_enrollment(enrollment, status=BatchEnrollment.Status.DROPPED, request=None, reason=""):
    enrollment.status = status
    enrollment.ended_on = timezone.localdate()
    enrollment.save(update_fields=["status", "ended_on"])
    log_action(request, "end_enrollment", enrollment, changes={"status": status}, reason=reason)
    _refresh([enrollment.batch_id])


@transaction.atomic
def transfer(student, from_batch, to_batch, request=None, reason=""):
    """Move a student between batches, keeping history and attendance intact."""
    current = BatchEnrollment.objects.select_for_update().filter(
        student=student, batch=from_batch, status=BatchEnrollment.Status.ACTIVE
    ).first()
    if current is None:
        raise ValueError("The student is not actively enrolled in the source batch.")
    current.status = BatchEnrollment.Status.TRANSFERRED
    current.ended_on = timezone.localdate()
    current.note = f"Transferred to {to_batch.code}"
    current.save(update_fields=["status", "ended_on", "note"])
    new, _ = BatchEnrollment.objects.get_or_create(
        student=student, batch=to_batch, status=BatchEnrollment.Status.ACTIVE,
        defaults={"tenant": student.tenant, "note": f"Transferred from {from_batch.code}"},
    )
    log_action(request, "transfer", student, changes={"from": from_batch.code, "to": to_batch.code}, reason=reason)
    _refresh([from_batch.id, to_batch.id])
    return new


def set_student_status(student, status, request=None):
    student.status = status
    student.save(update_fields=["status", "updated_at"])
    student.user.is_active = status != student.Status.INACTIVE
    student.user.save(update_fields=["is_active"])
    log_action(request, "student_status", student, changes={"status": status})
    batch_ids = list(student.enrollments.filter(status=BatchEnrollment.Status.ACTIVE).values_list("batch_id", flat=True))
    _refresh(batch_ids)
