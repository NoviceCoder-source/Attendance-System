"""Calendar and session models.

Three layers are kept separate on purpose:

* ``Session``            – the definition (what, who, which batches/centers, rules)
* ``SessionSchedule``    – a recurrence rule (when it repeats, at what time)
* ``SessionOccurrence``  – one concrete, dated instance with its own
                           attendance window, status and overrides.

Attendance records always point at an occurrence, never at the definition.
"""
import calendar
import zoneinfo
from datetime import date, datetime, timedelta

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import F, Q

from apps.common.models import TenantModel, TimeStampedModel


class DeliveryMode(models.TextChoices):
    PHYSICAL = "PHYSICAL", "Physical"
    REMOTE = "REMOTE", "Remote"
    HYBRID = "HYBRID", "Hybrid"


DEFAULT_CATEGORIES = [
    "Technical Training",
    "Lab / Practical",
    "Communication Skills",
    "Mock Interviews",
    "Assessments / Tests",
    "Doubt-Clearing",
    "Workshops",
    "Other",
]


class SessionCategory(TenantModel):
    name = models.CharField(max_length=80)
    color = models.CharField(max_length=7, default="#6c757d")
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]
        verbose_name_plural = "session categories"
        constraints = [models.UniqueConstraint(fields=["tenant", "name"], name="uniq_category_per_tenant")]

    def __str__(self):
        return self.name


class Holiday(TenantModel):
    date = models.DateField()
    name = models.CharField(max_length=120)
    center = models.ForeignKey("tenants.Center", null=True, blank=True, on_delete=models.CASCADE,
                               help_text="Blank = applies to every center.")

    class Meta:
        ordering = ["date"]
        indexes = [models.Index(fields=["tenant", "date"])]

    def __str__(self):
        return f"{self.date} {self.name}"


class Session(TenantModel, TimeStampedModel):
    class Status(models.TextChoices):
        ACTIVE = "ACTIVE", "Active"
        INACTIVE = "INACTIVE", "Inactive"

    name = models.CharField(max_length=150)
    category = models.ForeignKey(SessionCategory, on_delete=models.PROTECT, related_name="sessions")
    delivery_mode = models.CharField(max_length=10, choices=DeliveryMode.choices, default=DeliveryMode.PHYSICAL)
    trainer = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                related_name="sessions_led", limit_choices_to={"role": "TRAINER"})
    batches = models.ManyToManyField("academics.Batch", through="SessionBatch", related_name="sessions")
    centers = models.ManyToManyField("tenants.Center", through="SessionCenter", related_name="sessions")
    description = models.TextField(blank=True)
    remote_join_url = models.URLField(blank=True, help_text="Meeting link shown to remote students (optional).")
    # Optional per-session overrides of the institute attendance rules (blank = institute default).
    open_before_minutes = models.PositiveSmallIntegerField(null=True, blank=True)
    close_after_minutes = models.PositiveSmallIntegerField(null=True, blank=True)
    late_grace_minutes = models.PositiveSmallIntegerField(null=True, blank=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.ACTIVE)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name="+")

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name

    def rule(self, name):
        value = getattr(self, name)
        return value if value is not None else getattr(self.tenant.settings, name)

    def primary_timezone(self):
        center = self.centers.order_by("id").first()
        return zoneinfo.ZoneInfo(center.tz_name if center else self.tenant.timezone)


class SessionBatch(models.Model):
    session = models.ForeignKey(Session, on_delete=models.CASCADE, related_name="session_batches")
    batch = models.ForeignKey("academics.Batch", on_delete=models.CASCADE, related_name="session_links")

    class Meta:
        constraints = [models.UniqueConstraint(fields=["session", "batch"], name="uniq_session_batch")]


class SessionCenter(models.Model):
    session = models.ForeignKey(Session, on_delete=models.CASCADE, related_name="session_centers")
    center = models.ForeignKey("tenants.Center", on_delete=models.CASCADE, related_name="session_links")

    class Meta:
        constraints = [models.UniqueConstraint(fields=["session", "center"], name="uniq_session_center")]


class SessionSchedule(TenantModel, TimeStampedModel):
    class Recurrence(models.TextChoices):
        ONCE = "ONCE", "One time"
        DAILY = "DAILY", "Daily"
        WEEKLY = "WEEKLY", "Weekly"
        MONTHLY = "MONTHLY", "Monthly"
        CUSTOM = "CUSTOM", "Custom dates"

    WEEKDAY_CHOICES = [(str(i), name) for i, name in enumerate(calendar.day_abbr)]

    session = models.ForeignKey(Session, on_delete=models.CASCADE, related_name="schedules")
    recurrence = models.CharField(max_length=10, choices=Recurrence.choices, default=Recurrence.ONCE)
    start_date = models.DateField()
    end_date = models.DateField(null=True, blank=True, help_text="Required for recurring schedules.")
    start_time = models.TimeField()
    end_time = models.TimeField()
    interval = models.PositiveSmallIntegerField(default=1, help_text="Every N days/weeks/months.")
    weekdays = models.CharField(max_length=20, blank=True, help_text="Weekly: comma-separated weekday numbers, Mon=0.")
    month_day = models.PositiveSmallIntegerField(null=True, blank=True, help_text="Monthly: day of month (default: start date's day).")
    custom_dates = models.TextField(blank=True, help_text="Custom: one YYYY-MM-DD date per line or comma-separated.")
    skip_holidays = models.BooleanField(default=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["start_date", "start_time"]

    def __str__(self):
        return f"{self.session} – {self.get_recurrence_display()} {self.start_time:%H:%M}"

    def clean(self):
        if self.start_time and self.end_time and self.end_time <= self.start_time:
            raise ValidationError({"end_time": "End time must be after start time."})
        if self.recurrence not in (self.Recurrence.ONCE, self.Recurrence.CUSTOM) and not self.end_date:
            raise ValidationError({"end_date": "Recurring schedules need an end date."})
        if self.end_date and self.start_date and self.end_date < self.start_date:
            raise ValidationError({"end_date": "End date must be on or after the start date."})
        if self.recurrence == self.Recurrence.CUSTOM:
            try:
                dates = self.parsed_custom_dates()
            except ValueError as exc:
                raise ValidationError({"custom_dates": f"Invalid date: {exc}"})
            if not dates:
                raise ValidationError({"custom_dates": "Enter at least one date."})
        if self.recurrence == self.Recurrence.WEEKLY and self.weekdays:
            try:
                self.weekday_list()
            except ValueError:
                raise ValidationError({"weekdays": "Use weekday numbers 0 (Mon) to 6 (Sun)."})

    def weekday_list(self):
        if not self.weekdays:
            return [self.start_date.weekday()]
        days = sorted({int(x) for x in self.weekdays.replace(" ", "").split(",") if x != ""})
        if any(d < 0 or d > 6 for d in days):
            raise ValueError("weekday out of range")
        return days

    def parsed_custom_dates(self):
        raw = self.custom_dates.replace(",", "\n").split()
        return sorted({date.fromisoformat(item.strip()) for item in raw if item.strip()})

    def dates_between(self, first, last):
        """Yield every scheduled date d with first <= d <= last (inclusive)."""
        start = max(first, self.start_date)
        end = last if self.end_date is None else min(last, self.end_date)
        if start > end:
            return
        step = max(1, self.interval)
        rec = self.recurrence
        if rec == self.Recurrence.ONCE:
            if start <= self.start_date <= end:
                yield self.start_date
        elif rec == self.Recurrence.CUSTOM:
            for d in self.parsed_custom_dates():
                if start <= d <= end:
                    yield d
        elif rec == self.Recurrence.DAILY:
            offset = (start - self.start_date).days
            remainder = offset % step
            d = start if remainder == 0 else start + timedelta(days=step - remainder)
            while d <= end:
                yield d
                d += timedelta(days=step)
        elif rec == self.Recurrence.WEEKLY:
            weekdays = self.weekday_list()
            anchor = self.start_date - timedelta(days=self.start_date.weekday())  # Monday of first week
            d = start
            while d <= end:
                week_index = (d - anchor).days // 7
                if week_index % step == 0 and d.weekday() in weekdays:
                    yield d
                d += timedelta(days=1)
        elif rec == self.Recurrence.MONTHLY:
            day = self.month_day or self.start_date.day
            year, month = self.start_date.year, self.start_date.month
            while True:
                last_day = calendar.monthrange(year, month)[1]
                d = date(year, month, min(day, last_day))  # clamp e.g. 31 → 30/28
                if d > end:
                    break
                if d >= start:
                    yield d
                month += step
                while month > 12:
                    month -= 12
                    year += 1


class SessionOccurrence(TenantModel, TimeStampedModel):
    class Status(models.TextChoices):
        SCHEDULED = "SCHEDULED", "Scheduled"
        CANCELLED = "CANCELLED", "Cancelled"
        COMPLETED = "COMPLETED", "Completed"

    session = models.ForeignKey(Session, on_delete=models.CASCADE, related_name="occurrences")
    schedule = models.ForeignKey(SessionSchedule, null=True, blank=True, on_delete=models.SET_NULL, related_name="occurrences")
    slot_date = models.DateField(help_text="Date the recurrence rule produced (stable across reschedules).")
    start_at = models.DateTimeField()
    end_at = models.DateTimeField()
    attendance_open_at = models.DateTimeField()
    attendance_close_at = models.DateTimeField()
    trainer = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                related_name="occurrences_led")
    delivery_mode = models.CharField(max_length=10, choices=DeliveryMode.choices)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.SCHEDULED)
    is_override = models.BooleanField(default=False, help_text="Edited individually; schedule changes no longer touch it.")
    original_start_at = models.DateTimeField(null=True, blank=True)
    cancel_reason = models.CharField(max_length=200, blank=True)
    note = models.CharField(max_length=300, blank=True)
    finalized_at = models.DateTimeField(null=True, blank=True)
    reminder_sent_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["start_at"]
        constraints = [
            models.UniqueConstraint(fields=["schedule", "slot_date"], name="uniq_occurrence_per_slot"),
            models.CheckConstraint(condition=Q(end_at__gt=F("start_at")), name="occurrence_end_after_start"),
        ]
        indexes = [
            models.Index(fields=["tenant", "start_at"]),
            models.Index(fields=["status", "attendance_close_at"]),
            models.Index(fields=["trainer", "start_at"]),
        ]

    def __str__(self):
        return f"{self.session.name} @ {self.start_at:%Y-%m-%d %H:%M}"

    @property
    def duration_minutes(self):
        return max(0, int((self.end_at - self.start_at).total_seconds() // 60))

    def compute_windows(self):
        """Derive the attendance window from the session rules (database-driven)."""
        session = self.session
        self.attendance_open_at = self.start_at - timedelta(minutes=session.rule("open_before_minutes"))
        self.attendance_close_at = self.end_at + timedelta(minutes=session.rule("close_after_minutes"))

    def is_window_open(self, now):
        return self.status == self.Status.SCHEDULED and self.attendance_open_at <= now <= self.attendance_close_at

    def can_check_in(self, now):
        """Check-in is accepted from window open until the session's scheduled end."""
        return self.status == self.Status.SCHEDULED and self.finalized_at is None and self.attendance_open_at <= now <= self.end_at

    @property
    def allows_physical(self):
        return self.delivery_mode in (DeliveryMode.PHYSICAL, DeliveryMode.HYBRID)

    @property
    def allows_remote(self):
        return self.delivery_mode in (DeliveryMode.REMOTE, DeliveryMode.HYBRID)

    def window_state(self, now):
        if self.status == self.Status.CANCELLED:
            return "cancelled"
        if self.finalized_at:
            return "closed"
        if now < self.attendance_open_at:
            return "upcoming"
        if now <= self.end_at:
            return "open"
        if now <= self.attendance_close_at:
            return "checkout"
        return "closing"


class SessionEligibility(TenantModel):
    """A student expected at an occurrence, with the batch that put them there."""

    occurrence = models.ForeignKey(SessionOccurrence, on_delete=models.CASCADE, related_name="eligibilities")
    student = models.ForeignKey("academics.Student", on_delete=models.CASCADE, related_name="eligibilities")
    batch = models.ForeignKey("academics.Batch", on_delete=models.CASCADE, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["occurrence", "student"], name="uniq_eligibility")]
        indexes = [models.Index(fields=["student", "occurrence"])]


def aware(day, t, tz):
    return datetime.combine(day, t).replace(tzinfo=tz)
