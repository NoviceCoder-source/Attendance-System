from django import forms
from django.contrib.auth import password_validation

from apps.accounts.models import User
from apps.common.forms import NewPasswordInput, TenantFormMixin, TimeInput, bootstrapify
from apps.common.roles import Roles

from .models import Center, Tenant, TenantSettings


class ColorInput(forms.TextInput):
    input_type = "color"


BRANDING_FIELDS = [
    "name", "logo", "favicon", "primary_color", "secondary_color", "address", "contact_number",
    "email", "website", "login_title", "login_message", "report_footer", "timezone",
]


class BrandingForm(forms.ModelForm):
    class Meta:
        model = Tenant
        fields = BRANDING_FIELDS
        widgets = {"primary_color": ColorInput, "secondary_color": ColorInput, "address": forms.Textarea(attrs={"rows": 2})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        bootstrapify(self)
        for name in ("primary_color", "secondary_color"):
            self.fields[name].widget.attrs["class"] = "form-control form-control-color"


class TenantForm(BrandingForm):
    """Platform admin form: branding plus routing fields and activation."""

    class Meta(BrandingForm.Meta):
        fields = ["slug", "subdomain", "custom_domain", "is_active", *BRANDING_FIELDS]


class TenantCreateForm(TenantForm):
    admin_username = forms.CharField(max_length=150)
    admin_email = forms.EmailField(required=False)
    admin_password = forms.CharField(widget=NewPasswordInput)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        bootstrapify(self)

    def clean_admin_username(self):
        username = self.cleaned_data["admin_username"]
        if User.objects.filter(username__iexact=username).exists():
            raise forms.ValidationError("This username is taken.")
        return username

    def clean_admin_password(self):
        password = self.cleaned_data["admin_password"]
        password_validation.validate_password(password)
        return password

    def save(self, commit=True):
        tenant = super().save(commit=True)
        User.objects.create_user(
            username=self.cleaned_data["admin_username"],
            email=self.cleaned_data.get("admin_email", ""),
            password=self.cleaned_data["admin_password"],
            tenant=tenant,
            role=Roles.INSTITUTE_ADMIN,
        )
        return tenant


class TenantSettingsForm(forms.ModelForm):
    class Meta:
        model = TenantSettings
        exclude = ["tenant"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        bootstrapify(self)


class CenterForm(TenantFormMixin, forms.ModelForm):
    class Meta:
        model = Center
        fields = ["name", "code", "address", "latitude", "longitude", "geofence_radius_m", "timezone",
                  "opening_time", "closing_time", "contact_number", "is_active"]
        widgets = {"opening_time": TimeInput(), "closing_time": TimeInput(), "address": forms.Textarea(attrs={"rows": 2})}

    def clean_code(self):
        code = self.cleaned_data["code"].upper()
        qs = Center.objects.filter(tenant=self.tenant, code=code)
        if self.instance.pk:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise forms.ValidationError("A center with this code already exists.")
        return code

    def clean(self):
        data = super().clean()
        if (data.get("latitude") is None) != (data.get("longitude") is None):
            raise forms.ValidationError("Enter both latitude and longitude, or neither.")
        return data
