import csv
import io

from django.contrib import messages
from django.db import transaction
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from apps.audit.services import log_action
from apps.common.crud import TenantCreateView, TenantListView, TenantScopedMixin, TenantUpdateView
from apps.common.permissions import role_required, scoped_center_ids
from apps.common.roles import Roles
from apps.tenants.models import Center

from . import services
from .forms import BatchForm, CourseForm, EnrollForm, StudentForm, TransferForm
from .models import Batch, BatchEnrollment, Course, DeviceRegistry, Student


def scoped(request, model, center_lookup):
    qs = model.objects.filter(tenant=request.tenant)
    ids = scoped_center_ids(request.user)
    if ids is not None and center_lookup:
        qs = qs.filter(**{f"{center_lookup}__in": ids})
    return qs


# ------------------------------------------------------------------ courses
class CourseMixin:
    model = Course


class CourseListView(CourseMixin, TenantListView):
    title = "Courses"
    columns = (("Name", "name"), ("Code", "code"), ("Students", lambda c: c.n_students), ("Active", "is_active"))
    search_fields = ("name", "code")
    create_url_name = "academics:course_create"
    edit_url_name = "academics:course_edit"

    def get_queryset(self):
        return super().get_queryset().annotate(
            n_students=Count("students", filter=Q(students__status=Student.Status.ACTIVE))
        )


class CourseCreateView(CourseMixin, TenantCreateView):
    form_class = CourseForm
    title = "New course"
    list_url_name = "academics:course_list"


class CourseUpdateView(CourseMixin, TenantUpdateView):
    form_class = CourseForm
    title = "Edit course"
    list_url_name = "academics:course_list"


# ------------------------------------------------------------------ batches
class BatchMixin:
    model = Batch
    center_lookup = "center"
    select_related = ("center",)


class BatchListView(BatchMixin, TenantListView):
    title = "Batches"
    columns = (
        ("Batch", "name"), ("Code", "code"), ("Center", "center.code"),
        ("Students", lambda b: b.n_students), ("Active", "is_active"),
    )
    search_fields = ("name", "code")
    create_url_name = "academics:batch_create"
    detail_url_name = "academics:batch_detail"

    def get_queryset(self):
        return super().get_queryset().annotate(
            n_students=Count("enrollments", filter=Q(enrollments__status=BatchEnrollment.Status.ACTIVE))
        )


class BatchCreateView(BatchMixin, TenantCreateView):
    form_class = BatchForm
    title = "New batch"
    list_url_name = "academics:batch_list"


class BatchUpdateView(BatchMixin, TenantUpdateView):
    form_class = BatchForm
    title = "Edit batch"
    list_url_name = "academics:batch_list"


@role_required(*Roles.MANAGERS)
def batch_detail(request, pk):
    batch = get_object_or_404(scoped(request, Batch, "center").select_related("center"), pk=pk)
    enrollments = (
        batch.enrollments.filter(status=BatchEnrollment.Status.ACTIVE)
        .select_related("student__course")
        .order_by("student__full_name")
    )
    from apps.reports.services import student_rows

    stats = {row["student_id"]: row for row in student_rows(request.tenant, batch_ids=[batch.id])}
    rows = [(e, stats.get(e.student_id)) for e in enrollments]
    return render(request, "academics/batch_detail.html", {"batch": batch, "rows": rows})


# ------------------------------------------------------------------ students
class StudentMixin:
    model = Student
    center_lookup = "center"
    select_related = ("center", "course")


class StudentListView(StudentMixin, TenantListView):
    title = "Students"
    template_name = "academics/student_list.html"
    columns = (
        ("Student ID", "student_code"), ("Name", "full_name"), ("Mobile", "mobile"),
        ("Course", "course.name"), ("Center", "center.code"), ("Batches", lambda s: ", ".join(b.code for b in s.current_batches)),
        ("Status", "get_status_display"),
    )
    search_fields = ("student_code", "full_name", "mobile", "email")
    create_url_name = "academics:student_create"
    detail_url_name = "academics:student_detail"

    def get_queryset(self):
        from django.db.models import Prefetch

        qs = super().get_queryset().prefetch_related(
            Prefetch("enrollments", queryset=BatchEnrollment.objects.filter(status="ACTIVE").select_related("batch"),
                     to_attr="active_enrollments")
        )
        status = self.request.GET.get("status")
        if status:
            qs = qs.filter(status=status)
        course = self.request.GET.get("course", "")
        if course.isdigit():
            qs = qs.filter(course_id=course)
        batch = self.request.GET.get("batch")
        if batch:
            qs = qs.filter(enrollments__batch_id=batch, enrollments__status="ACTIVE")
        return qs

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["batches"] = scoped(self.request, Batch, "center").filter(is_active=True)
        ctx["courses"] = Course.objects.filter(tenant=self.request.tenant)
        ctx["statuses"] = Student.Status.choices
        return ctx

    def paginate_queryset(self, queryset, page_size):
        result = super().paginate_queryset(queryset, page_size)
        for s in result[2]:
            s.current_batches = [e.batch for e in s.active_enrollments]
        return result


class StudentCreateView(StudentMixin, TenantCreateView):
    form_class = StudentForm
    title = "Register student"
    list_url_name = "academics:student_list"

    def form_valid(self, form):
        response = super().form_valid(form)
        if form.generated_password:
            messages.warning(
                self.request,
                f"Login for {self.object.full_name}: Student ID '{self.object.student_code}', "
                f"temporary password '{form.generated_password}'. Share it securely; it is not shown again.",
            )
        return response

    def get_success_url(self):
        return reverse("academics:student_detail", args=[self.object.pk])


class StudentUpdateView(StudentMixin, TenantUpdateView):
    form_class = StudentForm
    title = "Edit student"
    list_url_name = "academics:student_list"

    def get_success_url(self):
        return reverse("academics:student_detail", args=[self.object.pk])


@role_required(*Roles.MANAGERS)
def student_detail(request, pk):
    student = get_object_or_404(scoped(request, Student, "center").select_related("center", "course", "user"), pk=pk)
    enroll_form = EnrollForm(tenant=request.tenant, user=request.user, prefix="enroll")
    transfer_form = TransferForm(tenant=request.tenant, user=request.user, student=student, prefix="transfer")
    if request.method == "POST":
        action = request.POST.get("action")
        if action == "enroll":
            enroll_form = EnrollForm(request.POST, tenant=request.tenant, user=request.user, prefix="enroll")
            if enroll_form.is_valid():
                services.enroll(student, enroll_form.cleaned_data["batch"], request=request)
                messages.success(request, "Enrolled.")
                return redirect("academics:student_detail", pk=pk)
        elif action == "transfer":
            transfer_form = TransferForm(request.POST, tenant=request.tenant, user=request.user, student=student, prefix="transfer")
            if transfer_form.is_valid():
                d = transfer_form.cleaned_data
                services.transfer(student, d["from_batch"], d["to_batch"], request=request, reason=d["reason"])
                messages.success(request, "Batch transfer completed.")
                return redirect("academics:student_detail", pk=pk)
        elif action == "end_enrollment":
            enrollment = get_object_or_404(student.enrollments, pk=request.POST.get("enrollment"), status="ACTIVE")
            new_status = request.POST.get("status", "DROPPED")
            if new_status not in BatchEnrollment.Status.values:
                new_status = BatchEnrollment.Status.DROPPED
            services.end_enrollment(enrollment, status=new_status, request=request)
            messages.success(request, "Enrollment ended.")
            return redirect("academics:student_detail", pk=pk)
        elif action == "device":
            device = get_object_or_404(student.devices, pk=request.POST.get("device"))
            new_status = request.POST.get("status")
            if new_status in DeviceRegistry.Status.values:
                device.status = new_status
                device.save(update_fields=["status"])
                log_action(request, "device_status", device, changes={"status": new_status})
                messages.success(request, "Device updated.")
            return redirect("academics:student_detail", pk=pk)
        elif action == "status":
            new_status = request.POST.get("status")
            if new_status in Student.Status.values:
                services.set_student_status(student, new_status, request=request)
                messages.success(request, "Status updated.")
            return redirect("academics:student_detail", pk=pk)
    from apps.reports.services import student_summary

    return render(request, "academics/student_detail.html", {
        "student": student,
        "enrollments": student.enrollments.select_related("batch__center"),
        "devices": student.devices.all(),
        "enroll_form": enroll_form,
        "transfer_form": transfer_form,
        "summary": student_summary(student),
        "recent": student.attendances.select_related("occurrence__session", "batch").order_by("-occurrence__start_at")[:20],
        "statuses": Student.Status.choices,
    })


CSV_HEADER = ["student_id", "full_name", "mobile", "email", "course_code", "center_code", "batch_codes", "joined_on", "notes"]


@role_required(Roles.INSTITUTE_ADMIN, Roles.CENTER_MANAGER, Roles.COORDINATOR)
def student_import(request):
    """Bulk registration from CSV: student_id, full_name, mobile, email, course_code, center_code, batch_codes (';'-separated).

    Optional: joined_on (YYYY-MM-DD; falls back to the date on the form, then today) and notes.
    """
    results = None
    if request.method == "POST" and request.FILES.get("file"):
        raw = request.FILES["file"].read().decode("utf-8-sig")
        reader = csv.DictReader(io.StringIO(raw))
        centers = {c.code.upper(): c for c in Center.objects.for_tenant(request.tenant)}
        courses = {c.code.upper(): c for c in Course.objects.for_tenant(request.tenant).filter(is_active=True)}
        batches = {b.code.upper(): b for b in Batch.objects.for_tenant(request.tenant)}
        created, errors, credentials = 0, [], []
        for line, row in enumerate(reader, start=2):
            data = {k.strip().lower(): (v or "").strip() for k, v in row.items() if k}
            center = centers.get(data.get("center_code", "").upper())
            if center is None:
                errors.append(f"Line {line}: unknown center '{data.get('center_code')}'")
                continue
            course = courses.get(data.get("course_code", "").upper())
            if course is None:
                errors.append(f"Line {line}: unknown course '{data.get('course_code') or ''}'")
                continue
            form = StudentForm(
                {"student_code": data.get("student_id"), "full_name": data.get("full_name"), "mobile": data.get("mobile"),
                 "email": data.get("email"), "course": course.pk, "center": center.pk,
                 "status": "ACTIVE",
                 "joined_on": data.get("joined_on") or request.POST.get("joined_on") or timezone.localdate(),
                 "notes": data.get("notes", "")},
                tenant=request.tenant, user=request.user,
            )
            if not form.is_valid():
                errors.append(f"Line {line}: " + "; ".join(f"{k}: {v[0]}" for k, v in form.errors.items()))
                continue
            with transaction.atomic():
                student = form.save()
                for code in filter(None, (c.strip().upper() for c in data.get("batch_codes", "").split(";"))):
                    if code in batches:
                        services.enroll(student, batches[code])
                    else:
                        errors.append(f"Line {line}: unknown batch '{code}' (student created)")
            created += 1
            credentials.append((student.student_code, form.generated_password))
        log_action(request, "student_import", None, changes={"created": created, "errors": len(errors)})
        results = {"created": created, "errors": errors, "credentials": credentials}
    return render(request, "academics/student_import.html", {"results": results, "header": ",".join(CSV_HEADER)})
