from django.conf import settings
from django.db import models

from apps.common.models import TenantModel


class Notification(TenantModel):
    class Kind(models.TextChoices):
        UPCOMING = "UPCOMING", "Upcoming session"
        ABSENCE = "ABSENCE", "Absence"
        LOW_ATTENDANCE = "LOW_ATTENDANCE", "Low attendance"
        RESCHEDULED = "RESCHEDULED", "Session rescheduled"
        CANCELLED = "CANCELLED", "Session cancelled"
        CORRECTION = "CORRECTION", "Attendance correction"
        DISCREPANCY = "DISCREPANCY", "Attendance discrepancy"
        GENERAL = "GENERAL", "General"

    recipient = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="notifications")
    kind = models.CharField(max_length=20, choices=Kind.choices, default=Kind.GENERAL)
    title = models.CharField(max_length=200)
    message = models.TextField(blank=True)
    link = models.CharField(max_length=300, blank=True)
    is_read = models.BooleanField(default=False)
    emailed = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["recipient", "is_read", "-created_at"])]

    def __str__(self):
        return self.title
