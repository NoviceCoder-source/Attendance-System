from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils import timezone

from apps.common.models import TenantModel, TimeStampedModel


class Course(TenantModel):
    name = models.CharField(max_length=150)
    code = models.CharField(max_length=20)
    description = models.TextField(blank=True)
    duration_weeks = models.PositiveSmallIntegerField(null=True, blank=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]
        constraints = [models.UniqueConstraint(fields=["tenant", "code"], name="uniq_course_code_per_tenant")]

    def __str__(self):
        return self.name


class Batch(TenantModel):
    """A group taught together. Its students may be on different courses (see ``Student.course``)."""

    center = models.ForeignKey("tenants.Center", on_delete=models.PROTECT, related_name="batches")
    name = models.CharField(max_length=120)
    code = models.CharField(max_length=30)
    trainers = models.ManyToManyField(settings.AUTH_USER_MODEL, blank=True, related_name="batches_trained",
                                      limit_choices_to={"role": "TRAINER"})
    start_date = models.DateField(null=True, blank=True)
    end_date = models.DateField(null=True, blank=True)
    default_start_time = models.TimeField(null=True, blank=True, help_text="Usual daily start (timetable hint).")
    default_end_time = models.TimeField(null=True, blank=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]
        verbose_name_plural = "batches"
        constraints = [models.UniqueConstraint(fields=["tenant", "code"], name="uniq_batch_code_per_tenant")]

    def __str__(self):
        return self.name


class Student(TenantModel, TimeStampedModel):
    class Status(models.TextChoices):
        ACTIVE = "ACTIVE", "Active"
        INACTIVE = "INACTIVE", "Inactive"
        COMPLETED = "COMPLETED", "Completed"

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="student")
    student_code = models.CharField("Student ID", max_length=30)
    full_name = models.CharField(max_length=150)
    mobile = models.CharField(max_length=20, blank=True)
    email = models.EmailField(blank=True)
    center = models.ForeignKey("tenants.Center", on_delete=models.PROTECT, related_name="students")
    # Nullable in the database only for records older than this field; forms require it.
    course = models.ForeignKey(Course, null=True, on_delete=models.PROTECT, related_name="students")
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.ACTIVE, db_index=True)
    joined_on = models.DateField(default=timezone.localdate)
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["full_name"]
        constraints = [models.UniqueConstraint(fields=["tenant", "student_code"], name="uniq_student_code_per_tenant")]

    def __str__(self):
        return f"{self.full_name} ({self.student_code})"

    def active_batches(self):
        return Batch.objects.filter(enrollments__student=self, enrollments__status=BatchEnrollment.Status.ACTIVE)


class BatchEnrollment(TenantModel):
    class Status(models.TextChoices):
        ACTIVE = "ACTIVE", "Active"
        TRANSFERRED = "TRANSFERRED", "Transferred"
        COMPLETED = "COMPLETED", "Completed"
        DROPPED = "DROPPED", "Dropped"

    student = models.ForeignKey(Student, on_delete=models.CASCADE, related_name="enrollments")
    batch = models.ForeignKey(Batch, on_delete=models.CASCADE, related_name="enrollments")
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.ACTIVE)
    enrolled_on = models.DateField(default=timezone.localdate)
    ended_on = models.DateField(null=True, blank=True)
    note = models.CharField(max_length=200, blank=True)

    class Meta:
        ordering = ["-enrolled_on"]
        constraints = [
            models.UniqueConstraint(
                fields=["student", "batch"], condition=Q(status="ACTIVE"), name="uniq_active_enrollment"
            )
        ]
        indexes = [models.Index(fields=["batch", "status"])]

    def __str__(self):
        return f"{self.student} → {self.batch} ({self.status})"


class DeviceRegistry(TenantModel):
    """Devices a student uses to mark attendance.

    The browser generates a random identifier kept in local storage; only its
    salted hash is stored. This deters casual proxy attendance but is not
    tamper-proof (clearing browser data creates a "new" device).
    """

    class Status(models.TextChoices):
        ACTIVE = "ACTIVE", "Active"
        PENDING = "PENDING", "Pending approval"
        REVOKED = "REVOKED", "Revoked"

    student = models.ForeignKey(Student, on_delete=models.CASCADE, related_name="devices")
    device_hash = models.CharField(max_length=64, db_index=True)
    label = models.CharField(max_length=120, blank=True)
    user_agent = models.CharField(max_length=300, blank=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.ACTIVE)
    first_seen_at = models.DateTimeField(auto_now_add=True)
    last_seen_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-first_seen_at"]
        verbose_name_plural = "device registry"
        constraints = [models.UniqueConstraint(fields=["student", "device_hash"], name="uniq_device_per_student")]

    def __str__(self):
        return self.label or f"Device {self.device_hash[:8]}"
