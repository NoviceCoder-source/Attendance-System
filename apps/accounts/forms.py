from django import forms
from django.contrib.auth import password_validation
from django.contrib.auth.forms import AuthenticationForm, PasswordChangeForm

from apps.common.forms import NewPasswordInput, TenantFormMixin, bootstrapify
from apps.common.roles import Roles

from .models import TrainerProfile, User

STAFF_ROLES = [(r, label) for r, label in Roles.CHOICES if r in (
    Roles.INSTITUTE_ADMIN, Roles.CENTER_MANAGER, Roles.COORDINATOR, Roles.TRAINER)]


class LoginForm(AuthenticationForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["username"].label = "Username or Student ID"
        bootstrapify(self)


class OwnPasswordChangeForm(PasswordChangeForm):
    """Change your own password; also ends a temporary password's life."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        bootstrapify(self)

    def clean(self):
        data = super().clean()
        new = data.get("new_password1")
        if new and new == data.get("old_password"):
            self.add_error("new_password1", "Choose a password different from the current one.")
        return data

    def save(self, commit=True):
        self.user.must_change_password = False
        return super().save(commit)


class StaffUserForm(TenantFormMixin, forms.ModelForm):
    role = forms.ChoiceField(choices=STAFF_ROLES)
    password = forms.CharField(widget=NewPasswordInput, required=False,
                               help_text="Required for new users. Leave blank to keep the current password.")
    specialization = forms.CharField(required=False, help_text="Trainers only.")

    class Meta:
        model = User
        fields = ["username", "first_name", "last_name", "email", "phone", "role", "centers", "is_active"]
        widgets = {"centers": forms.CheckboxSelectMultiple}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.pk and hasattr(self.instance, "trainer_profile"):
            self.fields["specialization"].initial = self.instance.trainer_profile.specialization

    def clean_password(self):
        password = self.cleaned_data.get("password")
        if not self.instance.pk and not password:
            raise forms.ValidationError("Set an initial password.")
        if password:
            password_validation.validate_password(password, self.instance)
        return password

    def save(self, commit=True):
        user = super().save(commit=False)
        user.tenant = self.tenant
        if self.cleaned_data.get("password"):
            user.set_password(self.cleaned_data["password"])
        user.save()
        self.save_m2m()
        if user.role == Roles.TRAINER:
            TrainerProfile.objects.update_or_create(
                user=user, defaults={"tenant": self.tenant, "specialization": self.cleaned_data.get("specialization", "")}
            )
        return user
