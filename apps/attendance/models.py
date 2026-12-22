from django.conf import settings
from django.db import models

from apps.common.models import TenantModel, TimeStampedModel


class AttendanceStatus(models.TextChoices):
    PRESENT = "PRESENT", "Present"
    LATE = "LATE", "Late"
    PARTIAL = "PARTIAL", "Partial"
    ABSENT = "ABSENT", "Absent"
    EXCUSED = "EXCUSED", "Excused"


class AttendanceMode(models.TextChoices):
    PHYSICAL = "PHYSICAL", "Physical"
    REMOTE = "REMOTE", "Remote"
    NONE = "NONE", "Not attended"


class VerificationMethod(models.TextChoices):
    QR_GPS = "QR_GPS", "QR + GPS"
    GPS = "GPS", "GPS only"
    REMOTE_TOKEN = "REMOTE_TOKEN", "Authenticated remote token"
    MANUAL = "MANUAL", "Manual (staff)"
    AUTO = "AUTO", "Automatic (system)"


class GpsStatus(models.TextChoices):
    VERIFIED = "VERIFIED", "Inside geofence"
    NOT_REQUIRED = "NOT_REQUIRED", "Not required"
    NOT_CONFIGURED = "NOT_CONFIGURED", "Center has no coordinates"
    SUSPICIOUS = "SUSPICIOUS", "Suspicious location"


class DeviceStatus(models.TextChoices):
    VERIFIED = "VERIFIED", "Registered device"
    NEW_DEVICE = "NEW_DEVICE", "Unregistered device"
    SHARED = "SHARED", "Device used by another student"
    MISSING = "MISSING", "No device id"


class SessionAttendance(TenantModel, TimeStampedModel):
    """One attendance record per student per session occurrence (enforced by the DB)."""

    occurrence = models.ForeignKey("scheduling.SessionOccurrence", on_delete=models.CASCADE, related_name="attendances")
    student = models.ForeignKey("academics.Student", on_delete=models.CASCADE, related_name="attendances")
    batch = models.ForeignKey("academics.Batch", null=True, on_delete=models.SET_NULL, related_name="+",
                              help_text="The student's original batch attribution for this session.")
    center = models.ForeignKey("tenants.Center", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    status = models.CharField(max_length=10, choices=AttendanceStatus.choices, db_index=True)
    original_status = models.CharField(max_length=10, choices=AttendanceStatus.choices, blank=True,
                                       help_text="System-computed status before any manual correction.")
    mode = models.CharField(max_length=10, choices=AttendanceMode.choices, default=AttendanceMode.NONE)
    verification_method = models.CharField(max_length=15, choices=VerificationMethod.choices, default=VerificationMethod.AUTO)
    gps_status = models.CharField(max_length=15, choices=GpsStatus.choices, default=GpsStatus.NOT_REQUIRED)
    device_status = models.CharField(max_length=12, choices=DeviceStatus.choices, blank=True)
    check_in_at = models.DateTimeField(null=True, blank=True)
    check_out_at = models.DateTimeField(null=True, blank=True)
    last_participation_at = models.DateTimeField(null=True, blank=True)
    participation_confirmations = models.PositiveSmallIntegerField(default=0)
    attended_minutes = models.PositiveIntegerField(default=0)
    scheduled_minutes = models.PositiveIntegerField(default=0)
    early_departure = models.BooleanField(default=False)
    is_flagged = models.BooleanField(default=False, db_index=True)
    flag_reasons = models.JSONField(default=list, blank=True)
    trainer_verified = models.BooleanField(null=True, blank=True, help_text="Trainer decision on a flagged record.")
    verified_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    manually_overridden = models.BooleanField(default=False)
    finalized = models.BooleanField(default=False)

    class Meta:
        ordering = ["-occurrence__start_at"]
        constraints = [models.UniqueConstraint(fields=["occurrence", "student"], name="uniq_attendance_per_occurrence")]
        indexes = [
            models.Index(fields=["tenant", "status"]),
            models.Index(fields=["student", "occurrence"]),
            models.Index(fields=["batch", "status"]),
        ]

    def __str__(self):
        return f"{self.student} – {self.occurrence} – {self.status}"

    def add_flag(self, reason):
        if reason not in self.flag_reasons:
            self.flag_reasons = [*self.flag_reasons, reason]
        self.is_flagged = True

    @property
    def is_checked_in(self):
        return self.check_in_at is not None and self.check_out_at is None


class AttendanceVerification(TenantModel):
    """Evidence trail: every check-in/out/participation attempt, successful or not."""

    class Event(models.TextChoices):
        CHECK_IN = "CHECK_IN", "Check-in"
        CHECK_OUT = "CHECK_OUT", "Check-out"
        PARTICIPATION = "PARTICIPATION", "Participation confirmation"
        REJECTED = "REJECTED", "Rejected attempt"
        TRAINER_REVIEW = "TRAINER_REVIEW", "Trainer review"

    attendance = models.ForeignKey(SessionAttendance, null=True, blank=True, on_delete=models.CASCADE, related_name="verifications")
    occurrence = models.ForeignKey("scheduling.SessionOccurrence", on_delete=models.CASCADE, related_name="+")
    student = models.ForeignKey("academics.Student", on_delete=models.CASCADE, related_name="+")
    event = models.CharField(max_length=15, choices=Event.choices)
    created_at = models.DateTimeField(auto_now_add=True)  # server time is authoritative
    center = models.ForeignKey("tenants.Center", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    latitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    longitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    accuracy_m = models.FloatField(null=True, blank=True)
    distance_m = models.FloatField(null=True, blank=True)
    qr_valid = models.BooleanField(null=True)
    device_hash = models.CharField(max_length=64, blank=True)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    user_agent = models.CharField(max_length=300, blank=True)
    success = models.BooleanField(default=True)
    message = models.CharField(max_length=300, blank=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["occurrence", "student"])]


class AttendanceCorrectionRequest(TenantModel, TimeStampedModel):
    class Status(models.TextChoices):
        PENDING = "PENDING", "Pending"
        APPROVED = "APPROVED", "Approved"
        REJECTED = "REJECTED", "Rejected"

    occurrence = models.ForeignKey("scheduling.SessionOccurrence", on_delete=models.CASCADE, related_name="correction_requests")
    student = models.ForeignKey("academics.Student", on_delete=models.CASCADE, related_name="correction_requests")
    attendance = models.ForeignKey(SessionAttendance, null=True, blank=True, on_delete=models.SET_NULL, related_name="correction_requests")
    requested_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+")
    requested_status = models.CharField(max_length=10, choices=AttendanceStatus.choices)
    reason = models.TextField()
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING, db_index=True)
    reviewed_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    reviewed_at = models.DateTimeField(null=True, blank=True)
    review_note = models.CharField(max_length=300, blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"Correction for {self.student} – {self.occurrence}"
