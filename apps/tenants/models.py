import secrets
import zoneinfo

from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator, RegexValidator
from django.db import models

from apps.common.models import TenantModel

hex_color = RegexValidator(r"^#[0-9a-fA-F]{6}$", "Use a hex colour such as #1A73E8.")
subdomain_validator = RegexValidator(r"^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$", "Lowercase letters, digits and hyphens only.")


def validate_timezone(value):
    if value and value not in zoneinfo.available_timezones():
        raise ValidationError(f"Unknown timezone: {value}")


def new_display_key():
    return secrets.token_urlsafe(24)


class Tenant(models.Model):
    """An independent institute with its own branding and data."""

    name = models.CharField(max_length=150)
    slug = models.SlugField(max_length=60, unique=True, help_text="Short identifier used in URLs, e.g. 'acme'.")
    subdomain = models.CharField(
        max_length=63, unique=True, null=True, blank=True, validators=[subdomain_validator],
        help_text="Optional: 'acme' resolves acme.<your-domain> to this institute.",
    )
    custom_domain = models.CharField(
        max_length=255, unique=True, null=True, blank=True,
        help_text="Optional full hostname, e.g. attendance.acme.com.",
    )
    logo = models.ImageField(upload_to="tenants/logos/", blank=True)
    favicon = models.ImageField(upload_to="tenants/favicons/", blank=True)
    primary_color = models.CharField(max_length=7, default="#1f4e79", validators=[hex_color])
    secondary_color = models.CharField(max_length=7, default="#f2a900", validators=[hex_color])
    address = models.TextField(blank=True)
    contact_number = models.CharField(max_length=30, blank=True)
    email = models.EmailField(blank=True)
    website = models.URLField(blank=True)
    login_title = models.CharField(max_length=150, blank=True, help_text="Heading on the login page.")
    login_message = models.CharField(max_length=300, blank=True, help_text="Short message under the login heading.")
    report_footer = models.CharField(max_length=300, blank=True, help_text="Footer printed on PDF reports.")
    timezone = models.CharField(max_length=64, default="Asia/Kolkata", validators=[validate_timezone])
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name

    def purge(self):
        """Permanently delete the institute and all of its data.

        Courses, centers and categories are PROTECTed against accidental
        deletion while in use, so dependent rows are removed in order first.
        Audit entries survive with their tenant set to NULL.
        """
        from django.db import transaction

        from apps.academics.models import Batch, Course, Student
        from apps.scheduling.models import Session, SessionCategory

        with transaction.atomic():
            Session.objects.filter(tenant=self).delete()
            Student.objects.filter(tenant=self).delete()
            Batch.objects.filter(tenant=self).delete()
            Course.objects.filter(tenant=self).delete()
            SessionCategory.objects.filter(tenant=self).delete()
            Center.objects.filter(tenant=self).delete()
            self.users.all().delete()
            self.delete()

    @property
    def settings(self):
        cached = getattr(self, "_settings_cache", None)
        if cached is None:
            cached, _ = TenantSettings.objects.get_or_create(tenant=self)
            self._settings_cache = cached
        return cached


class TenantSettings(models.Model):
    """Per-institute attendance policy. Defaults follow the specification."""

    class CalculationPolicy(models.TextChoices):
        MINUTES = "MINUTES", "Attended minutes / scheduled minutes"
        SESSIONS = "SESSIONS", "Sessions attended / eligible sessions"

    class PhysicalCheckInMethod(models.TextChoices):
        QR_GPS = "QR_GPS", "QR code + GPS (most secure, needs a classroom screen)"
        GPS_ONLY = "GPS_ONLY", "GPS location only (no QR / screen needed)"

    tenant = models.OneToOneField(Tenant, on_delete=models.CASCADE, related_name="settings_obj")
    open_before_minutes = models.PositiveSmallIntegerField(default=30, validators=[MaxValueValidator(240)])
    close_after_minutes = models.PositiveSmallIntegerField(default=30, validators=[MaxValueValidator(240)])
    late_grace_minutes = models.PositiveSmallIntegerField(default=10, validators=[MaxValueValidator(120)])
    min_attendance_percent = models.PositiveSmallIntegerField(
        default=75, validators=[MaxValueValidator(100)], help_text="Students below this are 'low attendance'."
    )
    min_participation_percent = models.PositiveSmallIntegerField(
        default=75, validators=[MaxValueValidator(100)],
        help_text="Attending less than this share of a session marks it Partial.",
    )
    calculation_policy = models.CharField(max_length=10, choices=CalculationPolicy.choices, default=CalculationPolicy.MINUTES)
    physical_check_in_method = models.CharField(
        "Classroom check-in method", max_length=10, choices=PhysicalCheckInMethod.choices,
        default=PhysicalCheckInMethod.QR_GPS,
        help_text="QR + GPS proves the student is in the room (needs a classroom screen). "
                  "GPS only needs no screen but only proves the student is near the center, so keep "
                  "the geofence radius small and the GPS accuracy limit strict.",
    )
    qr_rotation_seconds = models.PositiveSmallIntegerField(default=20, validators=[MinValueValidator(10), MaxValueValidator(120)])
    gps_max_accuracy_m = models.PositiveSmallIntegerField(
        default=150, help_text="Reject check-ins whose reported GPS accuracy is worse than this (metres)."
    )
    auto_register_first_device = models.BooleanField(default=True)
    strict_device_binding = models.BooleanField(
        default=False, help_text="Reject (instead of flag) check-ins from unregistered devices."
    )
    max_devices_per_student = models.PositiveSmallIntegerField(default=1, validators=[MinValueValidator(1)])
    remote_ping_interval_minutes = models.PositiveSmallIntegerField(
        default=15, validators=[MinValueValidator(5), MaxValueValidator(60)],
        help_text="Remote students confirm participation at roughly this interval.",
    )
    assume_checkout_at_session_end = models.BooleanField(
        default=True, help_text="Physical students who forget to check out are counted until the session end."
    )
    occurrence_horizon_days = models.PositiveSmallIntegerField(default=60, validators=[MinValueValidator(7), MaxValueValidator(366)])
    reminder_hours_before = models.PositiveSmallIntegerField(default=12)
    email_absence_alerts = models.BooleanField(default=False)

    def __str__(self):
        return f"Settings for {self.tenant}"


class Center(TenantModel):
    name = models.CharField(max_length=120)
    code = models.CharField(max_length=20)
    address = models.TextField(blank=True)
    latitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    longitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    geofence_radius_m = models.PositiveIntegerField(default=100, validators=[MinValueValidator(10), MaxValueValidator(5000)])
    timezone = models.CharField(max_length=64, blank=True, validators=[validate_timezone], help_text="Blank = institute timezone.")
    opening_time = models.TimeField(null=True, blank=True)
    closing_time = models.TimeField(null=True, blank=True)
    contact_number = models.CharField(max_length=30, blank=True)
    display_key = models.CharField(max_length=64, unique=True, default=new_display_key, editable=False)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]
        constraints = [models.UniqueConstraint(fields=["tenant", "code"], name="uniq_center_code_per_tenant")]

    def __str__(self):
        return f"{self.name} ({self.code})"

    @property
    def tz_name(self):
        return self.timezone or self.tenant.timezone

    @property
    def has_geofence(self):
        return self.latitude is not None and self.longitude is not None

    def rotate_display_key(self):
        self.display_key = new_display_key()
        self.save(update_fields=["display_key"])
