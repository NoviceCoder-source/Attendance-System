import secrets

from django import forms
from django.db import transaction
from django.db.models import Q

from apps.accounts.models import User
from apps.common.forms import DateInput, NewPasswordInput, TenantFormMixin, TimeInput
from apps.common.roles import Roles

from .models import Batch, BatchEnrollment, Course, Student


def _unique_code(form, model, field="code"):
    value = form.cleaned_data[field].strip().upper()
    qs = model.objects.filter(tenant=form.tenant, **{field: value})
    if form.instance.pk:
        qs = qs.exclude(pk=form.instance.pk)
    if qs.exists():
        raise forms.ValidationError("This code is already used in your institute.")
    return value


class CourseForm(TenantFormMixin, forms.ModelForm):
    class Meta:
        model = Course
        fields = ["name", "code", "description", "duration_weeks", "is_active"]
        widgets = {"description": forms.Textarea(attrs={"rows": 3})}

    def clean_code(self):
        return _unique_code(self, Course)


class BatchForm(TenantFormMixin, forms.ModelForm):
    class Meta:
        model = Batch
        fields = ["center", "name", "code", "trainers", "start_date", "end_date",
                  "default_start_time", "default_end_time", "is_active"]
        widgets = {
            "start_date": DateInput(), "end_date": DateInput(),
            "default_start_time": TimeInput(), "default_end_time": TimeInput(),
            "trainers": forms.CheckboxSelectMultiple,
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["trainers"].queryset = self.fields["trainers"].queryset.filter(role=Roles.TRAINER)

    def clean_code(self):
        return _unique_code(self, Batch)


class StudentForm(TenantFormMixin, forms.ModelForm):
    """Creates/edits the student and their login together."""

    batches = forms.ModelMultipleChoiceField(queryset=Batch.objects.filter(is_active=True), required=False,
                                             widget=forms.CheckboxSelectMultiple,
                                             help_text="New students are enrolled in these batches.")
    password = forms.CharField(required=False, widget=NewPasswordInput,
                               help_text="Leave blank to generate one (shown once after saving). "
                                         "The student must change it at first sign-in.")

    class Meta:
        model = Student
        fields = ["student_code", "full_name", "mobile", "email", "course", "center", "status", "joined_on", "notes"]
        widgets = {"joined_on": DateInput(), "notes": forms.Textarea(attrs={"rows": 2})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Offer active courses, plus the student's current one if it has been retired.
        courses = self.fields["course"].queryset
        self.fields["course"].queryset = courses.filter(Q(is_active=True) | Q(pk=self.instance.course_id))
        if self.instance.pk:
            del self.fields["batches"]
            self.fields["password"].help_text = ("Leave blank to keep the current password. If you set one, "
                                                 "the student must change it at the next sign-in.")
        self.generated_password = None

    def clean_student_code(self):
        return _unique_code(self, Student, "student_code")

    @transaction.atomic
    def save(self, commit=True):
        student = super().save(commit=False)
        password = self.cleaned_data.get("password")
        first, _, last = student.full_name.partition(" ")
        if student.pk:
            user = student.user
        else:
            user = User(username=f"{self.tenant.slug}-{student.student_code}".lower(), tenant=self.tenant, role=Roles.STUDENT)
            if not password:
                password = secrets.token_urlsafe(8)
                self.generated_password = password
        user.first_name, user.last_name, user.email = first, last, student.email
        if password:
            user.set_password(password)
            user.must_change_password = True
        user.save()
        student.user = user
        student.save()
        for batch in self.cleaned_data.get("batches") or []:
            from .services import enroll

            enroll(student, batch)
        return student


class EnrollForm(TenantFormMixin, forms.Form):
    batch = forms.ModelChoiceField(queryset=Batch.objects.filter(is_active=True))


class TransferForm(TenantFormMixin, forms.Form):
    from_batch = forms.ModelChoiceField(queryset=Batch.objects.all(), label="From batch")
    to_batch = forms.ModelChoiceField(queryset=Batch.objects.filter(is_active=True), label="To batch")
    reason = forms.CharField(required=False)

    def __init__(self, *args, student=None, **kwargs):
        super().__init__(*args, **kwargs)
        if student is not None:
            self.fields["from_batch"].queryset = self.fields["from_batch"].queryset.filter(
                enrollments__student=student, enrollments__status=BatchEnrollment.Status.ACTIVE
            )

    def clean(self):
        data = super().clean()
        if data.get("from_batch") and data.get("from_batch") == data.get("to_batch"):
            raise forms.ValidationError("Choose a different destination batch.")
        return data
