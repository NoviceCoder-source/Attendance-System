from django.contrib import admin

from .models import Batch, BatchEnrollment, Course, DeviceRegistry, Student

for model, fields in [
    (Course, ("name", "code", "tenant", "is_active")),
    (Batch, ("name", "code", "course", "center", "tenant", "is_active")),
    (Student, ("student_code", "full_name", "center", "status", "tenant")),
    (BatchEnrollment, ("student", "batch", "status", "enrolled_on")),
    (DeviceRegistry, ("student", "label", "status", "last_seen_at")),
]:
    admin.site.register(model, list_display=fields, list_filter=("tenant",))
