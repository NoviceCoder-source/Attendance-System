import json
from datetime import date

from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404, render

from apps.academics.models import Batch, Course, Student
from apps.accounts.models import User
from apps.common.permissions import role_required, scoped_center_ids
from apps.common.roles import Roles
from apps.scheduling.models import SessionCategory
from apps.tenants.models import Center

from . import services
from .exports import pdf_response, xlsx_response
from .services import Filters

REPORT_ROLES = tuple(Roles.MANAGERS)


def _ids(request, name):
    values = [v for v in request.GET.getlist(name) if v.isdigit()]
    return [int(v) for v in values] or None


def _date(value):
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError):
        return None


def build_filters(request):
    period = request.GET.get("period", "monthly")
    if period not in services.PERIODS:
        period = "monthly"
    start, end = services.period_range(period, anchor=_date(request.GET.get("anchor")),
                                       start=_date(request.GET.get("start")), end=_date(request.GET.get("end")))
    scope = scoped_center_ids(request.user)
    centers = _ids(request, "center")
    if scope is not None:
        centers = [c for c in (centers or scope) if c in scope]
    f = Filters(start=start, end=end, center_ids=centers, course_ids=_ids(request, "course"),
                batch_ids=_ids(request, "batch"), category_ids=_ids(request, "category"), trainer_ids=_ids(request, "trainer"))
    return period, f


def filter_context(request, period, f):
    tenant = request.tenant
    scope = scoped_center_ids(request.user)
    centers = Center.objects.for_tenant(tenant)
    batches = Batch.objects.for_tenant(tenant).select_related("course")
    if scope is not None:
        centers = centers.filter(id__in=scope)
        batches = batches.filter(center_id__in=scope)
    return {
        "period": period, "f": f, "periods": services.PERIODS,
        "opt_centers": centers, "opt_batches": batches,
        "opt_courses": Course.objects.for_tenant(tenant),
        "opt_categories": SessionCategory.objects.for_tenant(tenant),
        "opt_trainers": User.objects.filter(tenant=tenant, role=Roles.TRAINER),
        "querystring": request.GET.urlencode(),
    }


def _chart(rows, label_key):
    return json.dumps({
        "labels": [str(r.get(label_key) or "—") for r in rows],
        "values": [r["percent"] if r["percent"] is not None else 0 for r in rows],
    })


@role_required(*REPORT_ROLES)
def dashboard(request):
    metrics = services.dashboard_metrics(request.tenant, scoped_center_ids(request.user))
    return render(request, "reports/dashboard.html", {
        "m": metrics,
        "center_chart": _chart(metrics["by_center"], "batch__center__name"),
        "trend_chart": _chart(metrics["trend"], "label"),
    })


@role_required(*REPORT_ROLES)
def overview(request):
    """Management report: institute totals, trends, comparisons and trainer stats."""
    period, f = build_filters(request)
    tenant = request.tenant
    granularity = {"daily": "day", "weekly": "day", "monthly": "week", "quarterly": "month", "yearly": "month"}.get(period, "week")
    ctx = filter_context(request, period, f)
    trend_rows = services.trend(tenant, f, granularity)
    ctx.update({
        "summary": services.summarize(tenant, f),
        "by_center": services.grouped(tenant, ["batch__center__name"], f),
        "by_course": services.grouped(tenant, ["batch__course__name"], f),
        "by_batch": services.grouped(tenant, ["batch_id", "batch__name", "batch__course__name"], f, order_by=["batch__name"]),
        "by_category": services.grouped(tenant, ["occurrence__session__category__name"], f),
        "by_mode": services.grouped(tenant, ["mode"], f),
        "trend": trend_rows,
        "quarterly": services.trend(tenant, Filters(**{**f.__dict__, "start": None, "end": None}), "quarter"),
        "yearly": services.trend(tenant, Filters(**{**f.__dict__, "start": None, "end": None}), "year"),
        "trainers": services.trainer_stats(tenant, f),
        "declining": services.declining_students(tenant, Filters(center_ids=f.center_ids, batch_ids=f.batch_ids)),
        "trend_chart": _chart(trend_rows, "label"),
    })
    return render(request, "reports/overview.html", ctx)


@role_required(*REPORT_ROLES)
def students_report(request):
    period, f = build_filters(request)
    rows = services.student_rows(request.tenant, filters=f)
    if request.GET.get("low"):
        threshold = request.tenant.settings.min_attendance_percent
        rows = [r for r in rows if r["percent"] is not None and r["percent"] < threshold]
    ctx = filter_context(request, period, f)
    ctx.update(rows=rows, threshold=request.tenant.settings.min_attendance_percent)
    return render(request, "reports/students.html", ctx)


@role_required(*REPORT_ROLES)
def batch_report(request, pk):
    period, f = build_filters(request)
    batches = Batch.objects.for_tenant(request.tenant)
    scope = scoped_center_ids(request.user)
    if scope is not None:
        batches = batches.filter(center_id__in=scope)
    batch = get_object_or_404(batches.select_related("course", "center"), pk=pk)
    report = services.batch_report(request.tenant, batch, f)
    ctx = filter_context(request, period, f)
    ctx.update(batch=batch, r=report, trend_chart=_chart(report["trend"], "label"))
    return render(request, "reports/batch.html", ctx)


@role_required(*REPORT_ROLES)
def center_report(request):
    period, f = build_filters(request)
    tenant = request.tenant
    ctx = filter_context(request, period, f)
    by_center = services.grouped(tenant, ["batch__center_id", "batch__center__name"], f, order_by=["batch__center__name"])
    ctx.update({
        "by_center": by_center,
        "by_batch": services.grouped(tenant, ["batch__center__name", "batch_id", "batch__name"], f,
                                     order_by=["batch__center__name", "batch__name"]),
        "by_course": services.grouped(tenant, ["batch__center__name", "batch__course__name"], f,
                                      order_by=["batch__center__name", "batch__course__name"]),
        "center_chart": _chart(by_center, "batch__center__name"),
    })
    return render(request, "reports/centers.html", ctx)


@role_required(*REPORT_ROLES, Roles.STUDENT)
def student_report(request, pk):
    student = get_object_or_404(Student.objects.for_tenant(request.tenant).select_related("center"), pk=pk)
    if request.user.role == Roles.STUDENT and request.user.student.pk != student.pk:
        raise PermissionDenied
    scope = scoped_center_ids(request.user) if request.user.role != Roles.STUDENT else None
    if scope is not None and student.center_id not in scope:
        raise PermissionDenied
    period, f = build_filters(request)
    f.student_ids = [student.id]
    tenant = request.tenant
    history = (
        services.attendance_qs(tenant, f).select_related("occurrence__session__category", "batch").order_by("-occurrence__start_at")[:200]
    )
    ctx = filter_context(request, period, f)
    trend_rows = services.trend(tenant, f, "week")
    ctx.update({
        "student": student, "summary": services.summarize(tenant, f),
        "by_batch": services.grouped(tenant, ["batch__name"], f),
        "by_category": services.grouped(tenant, ["occurrence__session__category__name"], f),
        "by_mode": services.grouped(tenant, ["mode"], f),
        "history": history, "trend_chart": _chart(trend_rows, "label"),
    })
    return render(request, "reports/student.html", ctx)


# ------------------------------------------------------------------ exports
def _pct(v):
    return "" if v is None else f"{v:.1f}%"


STD_COLS = ["Total", "Present", "Late", "Partial", "Absent", "Excused", "Hours attended", "Attendance %"]


def _std(r):
    return [r["total"], r["present"], r["late"], r["partial"], r["absent"], r["excused"], r["attended_hours"], _pct(r["percent"])]


@role_required(*REPORT_ROLES)
def export(request, kind):
    period, f = build_filters(request)
    tenant = request.tenant
    subtitle = f"{f.start:%d %b %Y} – {f.end:%d %b %Y}"
    if kind == "students":
        title, headers = "Student attendance", ["Student ID", "Name", *STD_COLS]
        rows = [[r["student__student_code"], r["student__full_name"], *_std(r)] for r in services.student_rows(tenant, filters=f)]
    elif kind == "batches":
        title, headers = "Batch attendance", ["Batch", "Course", *STD_COLS]
        rows = [[r["batch__name"], r["batch__course__name"], *_std(r)]
                for r in services.grouped(tenant, ["batch__name", "batch__course__name"], f)]
    elif kind == "centers":
        title, headers = "Center attendance", ["Center", "Physical", "Remote", *STD_COLS]
        rows = [[r["batch__center__name"], r["physical"], r["remote"], *_std(r)]
                for r in services.grouped(tenant, ["batch__center__name"], f)]
    elif kind == "courses":
        title, headers = "Course attendance", ["Course", *STD_COLS]
        rows = [[r["batch__course__name"], *_std(r)] for r in services.grouped(tenant, ["batch__course__name"], f)]
    elif kind == "sessions":
        title, headers = "Session attendance", ["Date", "Session", "Category", *STD_COLS]
        grouped_rows = services.grouped(tenant, ["occurrence__start_at", "occurrence__session__name",
                                                 "occurrence__session__category__name"], f, order_by=["occurrence__start_at"])
        from django.utils import timezone

        rows = [[f"{timezone.localtime(r['occurrence__start_at']):%Y-%m-%d %H:%M}", r["occurrence__session__name"],
                 r["occurrence__session__category__name"], *_std(r)] for r in grouped_rows]
    elif kind == "trainers":
        title, headers = "Trainer session statistics", ["Trainer", "Scheduled", "Conducted", "Cancelled", "Hours", "Avg attendance %"]
        rows = [[r["name"], r["scheduled"], r["conducted"], r["cancelled"], r["hours"], _pct(r["percent"])]
                for r in services.trainer_stats(tenant, f)]
    else:
        raise PermissionDenied
    if request.GET.get("format") == "pdf":
        return pdf_response(title, headers, rows, tenant, subtitle)
    return xlsx_response(title, headers, rows, tenant, subtitle)
