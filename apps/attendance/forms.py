from datetime import timedelta

from django import forms
from django.utils import timezone

from apps.common.forms import bootstrapify
from apps.scheduling.models import SessionOccurrence

from .models import AttendanceCorrectionRequest, AttendanceStatus


class OccurrenceChoiceField(forms.ModelChoiceField):
    def label_from_instance(self, obj):
        return f"{timezone.localtime(obj.start_at):%d %b %H:%M} – {obj.session.name}"


class CorrectionRequestForm(forms.ModelForm):
    occurrence = OccurrenceChoiceField(queryset=SessionOccurrence.objects.none(), label="Session")
    requested_status = forms.ChoiceField(
        choices=[(AttendanceStatus.PRESENT, "Present"), (AttendanceStatus.LATE, "Late"),
                 (AttendanceStatus.PARTIAL, "Partial"), (AttendanceStatus.EXCUSED, "Excused (leave/medical)")],
    )

    class Meta:
        model = AttendanceCorrectionRequest
        fields = ["occurrence", "requested_status", "reason"]
        widgets = {"reason": forms.Textarea(attrs={"rows": 3})}

    def __init__(self, *args, student=None, **kwargs):
        super().__init__(*args, **kwargs)
        since = timezone.now() - timedelta(days=30)
        self.fields["occurrence"].queryset = (
            SessionOccurrence.objects.filter(eligibilities__student=student, start_at__gte=since, start_at__lte=timezone.now())
            .exclude(status=SessionOccurrence.Status.CANCELLED).select_related("session").order_by("-start_at")
        )
        self.student = student
        bootstrapify(self)

    def clean_occurrence(self):
        occ = self.cleaned_data["occurrence"]
        if AttendanceCorrectionRequest.objects.filter(occurrence=occ, student=self.student, status="PENDING").exists():
            raise forms.ValidationError("You already have a pending request for this session.")
        return occ


class OverrideForm(forms.Form):
    status = forms.ChoiceField(choices=AttendanceStatus.choices)
    reason = forms.CharField(max_length=300)


class DiscrepancyForm(forms.Form):
    occurrence = OccurrenceChoiceField(queryset=SessionOccurrence.objects.none(), label="Session")
    details = forms.CharField(widget=forms.Textarea(attrs={"rows": 2}), max_length=1000)

    def __init__(self, *args, occurrences=None, **kwargs):
        super().__init__(*args, **kwargs)
        ids = [o.id for o in occurrences] if isinstance(occurrences, list) else occurrences.values_list("id", flat=True)
        self.fields["occurrence"].queryset = SessionOccurrence.objects.filter(id__in=list(ids)).select_related("session")
        bootstrapify(self)
