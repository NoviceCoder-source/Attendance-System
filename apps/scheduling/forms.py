from django import forms
from django.utils import timezone

from apps.academics.models import Batch
from apps.accounts.models import User
from apps.common.forms import DateInput, DateTimeInput, TenantFormMixin, TimeInput
from apps.common.roles import Roles
from apps.tenants.models import Center

from .models import DeliveryMode, Holiday, Session, SessionCategory, SessionSchedule


class CategoryForm(TenantFormMixin, forms.ModelForm):
    class Meta:
        model = SessionCategory
        fields = ["name", "color", "is_active"]
        widgets = {"color": forms.TextInput(attrs={"type": "color"})}


class HolidayForm(TenantFormMixin, forms.ModelForm):
    class Meta:
        model = Holiday
        fields = ["date", "name", "center"]
        widgets = {"date": DateInput()}


class SessionForm(TenantFormMixin, forms.ModelForm):
    batches = forms.ModelMultipleChoiceField(
        queryset=Batch.objects.filter(is_active=True).select_related("course"), widget=forms.CheckboxSelectMultiple,
        help_text="One session can serve several batches; their students are merged without duplicates.",
    )
    centers = forms.ModelMultipleChoiceField(
        queryset=Center.objects.filter(is_active=True), widget=forms.CheckboxSelectMultiple, required=False,
        help_text="Where the session physically happens. Blank = the selected batches' centers.",
    )

    class Meta:
        model = Session
        fields = ["name", "category", "delivery_mode", "trainer", "batches", "centers", "description",
                  "remote_join_url", "open_before_minutes", "close_after_minutes", "late_grace_minutes", "status"]
        widgets = {"description": forms.Textarea(attrs={"rows": 2})}
        help_texts = {
            "open_before_minutes": "Blank = institute default.",
            "close_after_minutes": "Blank = institute default.",
            "late_grace_minutes": "Blank = institute default.",
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["trainer"].queryset = User.objects.filter(tenant=self.tenant, role=Roles.TRAINER, is_active=True)
        self.fields["category"].queryset = self.fields["category"].queryset.filter(is_active=True)
        if self.instance.pk:
            self.fields["batches"].initial = self.instance.batches.all()
            self.fields["centers"].initial = self.instance.centers.all()

    def clean(self):
        data = super().clean()
        mode = data.get("delivery_mode")
        batches = data.get("batches")
        centers = data.get("centers")
        if batches is not None and not centers:
            ids = {b.center_id for b in batches}
            data["centers"] = Center.objects.filter(id__in=ids)
        if mode in (DeliveryMode.PHYSICAL, DeliveryMode.HYBRID) and batches is not None and not data.get("centers"):
            raise forms.ValidationError("Physical and hybrid sessions need at least one center.")
        return data

    def save(self, commit=True):
        session = super().save(commit=False)
        if not session.pk and self.user is not None:
            session.created_by = self.user
        session.save()
        session.batches.set(self.cleaned_data["batches"])
        session.centers.set(self.cleaned_data["centers"])
        return session


class ScheduleForm(TenantFormMixin, forms.ModelForm):
    weekday_choices = forms.MultipleChoiceField(
        choices=SessionSchedule.WEEKDAY_CHOICES, required=False, widget=forms.CheckboxSelectMultiple,
        label="Weekdays (weekly)",
    )

    class Meta:
        model = SessionSchedule
        fields = ["recurrence", "start_date", "end_date", "start_time", "end_time", "interval", "weekday_choices",
                  "month_day", "custom_dates", "skip_holidays", "is_active"]
        widgets = {
            "start_date": DateInput(), "end_date": DateInput(), "start_time": TimeInput(), "end_time": TimeInput(),
            "custom_dates": forms.Textarea(attrs={"rows": 2, "placeholder": "2026-01-15, 2026-01-22"}),
        }

    def __init__(self, *args, session=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.session = session
        if self.instance.pk and self.instance.weekdays:
            self.fields["weekday_choices"].initial = self.instance.weekdays.split(",")
        if not self.instance.pk:
            self.fields["start_date"].initial = timezone.localdate()

    def clean(self):
        data = super().clean()
        self.instance.weekdays = ",".join(sorted(data.get("weekday_choices") or []))
        return data

    def save(self, commit=True):
        schedule = super().save(commit=False)
        if self.session is not None:
            schedule.session = self.session
        schedule.weekdays = ",".join(sorted(self.cleaned_data.get("weekday_choices") or []))
        if commit:
            schedule.save()
        return schedule


class RescheduleForm(forms.Form):
    start_at = forms.DateTimeField(widget=DateTimeInput(attrs={"class": "form-control"}))
    end_at = forms.DateTimeField(widget=DateTimeInput(attrs={"class": "form-control"}))
    reason = forms.CharField(required=False, widget=forms.TextInput(attrs={"class": "form-control"}))

    def clean(self):
        data = super().clean()
        if data.get("start_at") and data.get("end_at") and data["end_at"] <= data["start_at"]:
            raise forms.ValidationError("End must be after start.")
        return data


class SubstituteForm(forms.Form):
    trainer = forms.ModelChoiceField(queryset=User.objects.none(), widget=forms.Select(attrs={"class": "form-select"}))
    reason = forms.CharField(required=False, widget=forms.TextInput(attrs={"class": "form-control"}))

    def __init__(self, *args, tenant=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["trainer"].queryset = User.objects.filter(tenant=tenant, role=Roles.TRAINER, is_active=True)
