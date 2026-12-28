from django.contrib.auth.models import AbstractUser
from django.core.exceptions import ValidationError
from django.db import models

from apps.common.models import TenantModel
from apps.common.roles import Roles


class User(AbstractUser):
    """A login. Every user except platform admins belongs to exactly one tenant."""

    Role = Roles

    tenant = models.ForeignKey(
        "tenants.Tenant", null=True, blank=True, on_delete=models.CASCADE, related_name="users"
    )
    role = models.CharField(max_length=20, choices=Roles.CHOICES, default=Roles.STUDENT, db_index=True)
    must_change_password = models.BooleanField(
        default=False, help_text="Signed in with a temporary password: must choose a new one before using the app.")
    phone = models.CharField(max_length=30, blank=True)
    centers = models.ManyToManyField(
        "tenants.Center", blank=True, related_name="staff",
        help_text="Centers this staff member works at (limits Center Managers' access).",
    )

    def clean(self):
        super().clean()
        if self.role != Roles.PLATFORM_ADMIN and self.tenant_id is None:
            raise ValidationError({"tenant": "Users other than platform admins must belong to an institute."})

    @property
    def display_name(self):
        return self.get_full_name() or self.username

    @property
    def is_platform_admin(self):
        return self.role == Roles.PLATFORM_ADMIN

    @property
    def is_manager(self):
        return self.role in Roles.MANAGERS

    @property
    def is_trainer(self):
        return self.role == Roles.TRAINER

    @property
    def is_student(self):
        return self.role == Roles.STUDENT

    def __str__(self):
        return self.display_name


class TrainerProfile(TenantModel):
    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name="trainer_profile")
    specialization = models.CharField(max_length=150, blank=True)
    bio = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)

    def __str__(self):
        return self.user.display_name
