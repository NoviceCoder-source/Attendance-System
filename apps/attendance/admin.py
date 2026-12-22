from django.contrib import admin

from .models import AttendanceCorrectionRequest, AttendanceVerification, SessionAttendance


@admin.register(SessionAttendance)
class SessionAttendanceAdmin(admin.ModelAdmin):
    list_display = ("student", "occurrence", "status", "mode", "check_in_at", "attended_minutes", "is_flagged")
    list_filter = ("tenant", "status", "mode", "is_flagged")
    raw_id_fields = ("occurrence", "student")

    def has_change_permission(self, request, obj=None):
        return False  # changes must go through the audited override workflow


@admin.register(AttendanceVerification)
class VerificationAdmin(admin.ModelAdmin):
    list_display = ("student", "occurrence", "event", "success", "created_at", "distance_m")
    list_filter = ("tenant", "event", "success")

    def has_change_permission(self, request, obj=None):
        return False


admin.site.register(AttendanceCorrectionRequest, list_display=("student", "occurrence", "requested_status", "status"),
                    list_filter=("tenant", "status"))
