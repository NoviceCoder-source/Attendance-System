"""Attendance analytics built on database aggregation.

All numbers are computed with GROUP BY queries over ``SessionAttendance``;
individual attendance rows are never loaded into Python for reports.

Only finalized occurrences (status COMPLETED) count. Cancelled sessions are
never finalized, so they are excluded automatically; EXCUSED records are
excluded from the denominator.
"""
import calendar
import zoneinfo
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

from django.db.models import Count, F, Q, Sum
from django.db.models.functions import Coalesce, TruncDate, TruncMonth, TruncQuarter, TruncWeek, TruncYear
from django.utils import timezone

from apps.academics.models import BatchEnrollment, Student
from apps.attendance.models import AttendanceMode, AttendanceStatus, SessionAttendance
from apps.scheduling.models import SessionOccurrence

S = AttendanceStatus

AGGREGATES = {
    "total": Count("id"),
    "present": Count("id", filter=Q(status=S.PRESENT)),
    "late": Count("id", filter=Q(status=S.LATE)),
    "partial": Count("id", filter=Q(status=S.PARTIAL)),
    "absent": Count("id", filter=Q(status=S.ABSENT)),
    "excused": Count("id", filter=Q(status=S.EXCUSED)),
    "physical": Count("id", filter=Q(mode=AttendanceMode.PHYSICAL)),
    "remote": Count("id", filter=Q(mode=AttendanceMode.REMOTE)),
    "attended_minutes": Coalesce(Sum("attended_minutes", filter=~Q(status=S.EXCUSED)), 0),
    "scheduled_minutes": Coalesce(Sum("scheduled_minutes", filter=~Q(status=S.EXCUSED)), 0),
}

PERIODS = ["daily", "weekly", "monthly", "quarterly", "yearly", "custom"]


@dataclass
class Filters:
    start: date = None
    end: date = None  # inclusive
    center_ids: list = None  # role scoping or explicit filter
    course_ids: list = None
    batch_ids: list = None
    category_ids: list = None
    trainer_ids: list = None
    student_ids: list = None


def period_range(period, anchor=None, start=None, end=None):
    """Return (start, end) inclusive dates for a named reporting period."""
    anchor = anchor or timezone.localdate()
    if period == "daily":
        return anchor, anchor
    if period == "weekly":
        first = anchor - timedelta(days=anchor.weekday())
        return first, first + timedelta(days=6)
    if period == "monthly":
        return anchor.replace(day=1), anchor.replace(day=calendar.monthrange(anchor.year, anchor.month)[1])
    if period == "quarterly":
        q_start_month = 3 * ((anchor.month - 1) // 3) + 1
        first = date(anchor.year, q_start_month, 1)
        last_month = q_start_month + 2
        return first, date(anchor.year, last_month, calendar.monthrange(anchor.year, last_month)[1])
    if period == "yearly":
        return date(anchor.year, 1, 1), date(anchor.year, 12, 31)
    start = start or anchor - timedelta(days=29)
    end = end or anchor
    return (start, end) if start <= end else (end, start)


def _tz(tenant):
    return zoneinfo.ZoneInfo(tenant.timezone)


def attendance_qs(tenant, f=None):
    f = f or Filters()
    tz = _tz(tenant)
    qs = SessionAttendance.objects.filter(tenant=tenant, occurrence__status=SessionOccurrence.Status.COMPLETED)
    if f.start:
        qs = qs.filter(occurrence__start_at__gte=datetime.combine(f.start, time.min, tz))
    if f.end:
        qs = qs.filter(occurrence__start_at__lt=datetime.combine(f.end + timedelta(days=1), time.min, tz))
    if f.center_ids is not None:
        qs = qs.filter(batch__center_id__in=f.center_ids)
    if f.course_ids:
        qs = qs.filter(student__course_id__in=f.course_ids)
    if f.batch_ids:
        qs = qs.filter(batch_id__in=f.batch_ids)
    if f.category_ids:
        qs = qs.filter(occurrence__session__category_id__in=f.category_ids)
    if f.trainer_ids:
        qs = qs.filter(occurrence__trainer_id__in=f.trainer_ids)
    if f.student_ids:
        qs = qs.filter(student_id__in=f.student_ids)
    return qs


def add_percentages(row, policy):
    counted = row["total"] - row["excused"]
    row["session_percent"] = round((row["present"] + row["late"]) * 100 / counted, 1) if counted else None
    sched = row["scheduled_minutes"]
    row["minute_percent"] = round(row["attended_minutes"] * 100 / sched, 1) if sched else None
    row["percent"] = row["minute_percent"] if policy.calculation_policy == "MINUTES" else row["session_percent"]
    row["attended_hours"] = round(row["attended_minutes"] / 60, 1)
    return row


def summarize(tenant, f=None, qs=None):
    qs = qs if qs is not None else attendance_qs(tenant, f)
    row = qs.aggregate(**AGGREGATES)
    return add_percentages(row, tenant.settings)


def grouped(tenant, fields, f=None, qs=None, order_by=None):
    qs = qs if qs is not None else attendance_qs(tenant, f)
    policy = tenant.settings
    rows = qs.values(*fields).annotate(**AGGREGATES).order_by(*(order_by or fields))
    return [add_percentages(dict(r), policy) for r in rows]


def student_rows(tenant, start=None, end=None, batch_ids=None, center_ids=None, filters=None):
    f = filters or Filters(start=start, end=end, batch_ids=batch_ids, center_ids=center_ids)
    rows = grouped(tenant, ["student_id", "student__full_name", "student__student_code", "student__course__name"], f,
                   order_by=["student__full_name"])
    return rows


def trend(tenant, f=None, granularity="week"):
    trunc = {"day": TruncDate, "week": TruncWeek, "month": TruncMonth, "quarter": TruncQuarter, "year": TruncYear}[granularity]
    qs = attendance_qs(tenant, f).annotate(period=trunc("occurrence__start_at", tzinfo=_tz(tenant)))
    rows = grouped(tenant, ["period"], qs=qs)
    for row in rows:
        p = row["period"]
        if isinstance(p, datetime):
            p = p.date()
        row["period"] = p
        row["label"] = {
            "day": f"{p:%d %b}", "week": f"Wk {p:%d %b}", "month": f"{p:%b %Y}",
            "quarter": f"Q{(p.month - 1) // 3 + 1} {p.year}", "year": f"{p.year}",
        }[granularity]
    return rows


# ------------------------------------------------------------------ student-level
def student_summary(student, start=None, end=None):
    f = Filters(student_ids=[student.id], start=start, end=end)
    return summarize(student.tenant, f)


def student_breakdowns(student):
    tenant = student.tenant
    f = Filters(student_ids=[student.id])
    today = timezone.localdate()
    return {
        "by_batch": grouped(tenant, ["batch__name"], f),
        "by_category": grouped(tenant, ["occurrence__session__category__name"], f),
        "by_mode": grouped(tenant, ["mode"], f),
        "weekly": trend(tenant, Filters(student_ids=[student.id], start=today - timedelta(weeks=8)), "week"),
        "monthly": trend(tenant, Filters(student_ids=[student.id], start=today - timedelta(days=365)), "month"),
    }


# ------------------------------------------------------------------ batch / center / management
def batch_report(tenant, batch, f):
    f.batch_ids = [batch.id]
    tz = _tz(tenant)
    occ = SessionOccurrence.objects.filter(tenant=tenant, session__session_batches__batch=batch)
    if f.start:
        occ = occ.filter(start_at__gte=datetime.combine(f.start, time.min, tz))
    if f.end:
        occ = occ.filter(start_at__lt=datetime.combine(f.end + timedelta(days=1), time.min, tz))
    occ_counts = occ.aggregate(
        scheduled=Count("id", filter=~Q(status=SessionOccurrence.Status.CANCELLED), distinct=True),
        conducted=Count("id", filter=Q(status=SessionOccurrence.Status.COMPLETED), distinct=True),
        cancelled=Count("id", filter=Q(status=SessionOccurrence.Status.CANCELLED), distinct=True),
    )
    students = grouped(tenant, ["student_id", "student__full_name", "student__student_code"], f, order_by=["student__full_name"])
    threshold = tenant.settings.min_attendance_percent
    sessions = grouped(tenant, ["occurrence_id", "occurrence__session__name", "occurrence__start_at"], f,
                       order_by=["-occurrence__start_at"])
    return {
        "summary": summarize(tenant, f),
        "enrolled": batch.enrollments.filter(status=BatchEnrollment.Status.ACTIVE).count(),
        "occurrences": occ_counts,
        "students": students,
        "sessions": sessions,
        "low": [r for r in students if r["percent"] is not None and r["percent"] < threshold],
        "trend": trend(tenant, f, "week"),
    }


def declining_students(tenant, f=None, window_days=30, drop_points=15):
    """Students whose attendance fell by at least ``drop_points`` vs the previous window."""
    today = timezone.localdate()
    base = f or Filters()
    recent = Filters(**{**base.__dict__, "start": today - timedelta(days=window_days - 1), "end": today})
    previous = Filters(**{**base.__dict__, "start": today - timedelta(days=2 * window_days - 1),
                          "end": today - timedelta(days=window_days)})
    fields = ["student_id", "student__full_name", "student__student_code"]
    now_rows = {r["student_id"]: r for r in grouped(tenant, fields, recent)}
    result = []
    for row in grouped(tenant, fields, previous):
        current = now_rows.get(row["student_id"])
        if current and row["percent"] is not None and current["percent"] is not None:
            drop = row["percent"] - current["percent"]
            if drop >= drop_points:
                result.append({**current, "previous_percent": row["percent"], "drop": round(drop, 1)})
    return sorted(result, key=lambda r: -r["drop"])


def trainer_stats(tenant, f):
    tz = _tz(tenant)
    occ = SessionOccurrence.objects.filter(tenant=tenant, trainer__isnull=False)
    if f.start:
        occ = occ.filter(start_at__gte=datetime.combine(f.start, time.min, tz))
    if f.end:
        occ = occ.filter(start_at__lt=datetime.combine(f.end + timedelta(days=1), time.min, tz))
    if f.trainer_ids:
        occ = occ.filter(trainer_id__in=f.trainer_ids)
    sessions = {
        r["trainer_id"]: r for r in occ.values("trainer_id", "trainer__first_name", "trainer__last_name", "trainer__username").annotate(
            scheduled=Count("id"),
            conducted=Count("id", filter=Q(status=SessionOccurrence.Status.COMPLETED)),
            cancelled=Count("id", filter=Q(status=SessionOccurrence.Status.CANCELLED)),
            hours=Coalesce(Sum(F("end_at") - F("start_at"), filter=Q(status=SessionOccurrence.Status.COMPLETED)), timedelta(0)),
        )
    }
    att = {r["occurrence__trainer_id"]: r for r in grouped(tenant, ["occurrence__trainer_id"], f)}
    rows = []
    for tid, r in sessions.items():
        name = f"{r['trainer__first_name']} {r['trainer__last_name']}".strip() or r["trainer__username"]
        a = att.get(tid, {})
        rows.append({"trainer_id": tid, "name": name, "scheduled": r["scheduled"], "conducted": r["conducted"],
                     "cancelled": r["cancelled"], "hours": round(r["hours"].total_seconds() / 3600, 1),
                     "percent": a.get("percent")})
    return sorted(rows, key=lambda r: r["name"])


def dashboard_metrics(tenant, center_ids=None):
    """Numbers for the admin dashboard; every value is a single aggregate query."""
    now = timezone.now()
    tz = _tz(tenant)
    today = timezone.localdate(now, tz)
    day_start = datetime.combine(today, time.min, tz)
    day_end = day_start + timedelta(days=1)

    students = Student.objects.filter(tenant=tenant, status=Student.Status.ACTIVE)
    occ = SessionOccurrence.objects.filter(tenant=tenant)
    att = SessionAttendance.objects.filter(tenant=tenant)
    if center_ids is not None:
        students = students.filter(center_id__in=center_ids)
        occ = occ.filter(Q(session__session_centers__center_id__in=center_ids) | Q(session__session_batches__batch__center_id__in=center_ids)).distinct()
        att = att.filter(batch__center_id__in=center_ids)

    today_occ = occ.filter(start_at__gte=day_start, start_at__lt=day_end)
    counts = today_occ.aggregate(
        scheduled=Count("id", filter=~Q(status=SessionOccurrence.Status.CANCELLED), distinct=True),
        completed=Count("id", filter=Q(status=SessionOccurrence.Status.COMPLETED), distinct=True),
        cancelled=Count("id", filter=Q(status=SessionOccurrence.Status.CANCELLED), distinct=True),
        running=Count("id", filter=Q(status=SessionOccurrence.Status.SCHEDULED, start_at__lte=now, end_at__gte=now), distinct=True),
    )
    present_now = att.filter(
        occurrence__start_at__lte=now, occurrence__end_at__gte=now, check_in_at__isnull=False, check_out_at__isnull=True,
    ).values("student_id").distinct().count()

    last30 = Filters(start=today - timedelta(days=29), end=today, center_ids=center_ids)
    threshold = tenant.settings.min_attendance_percent
    students_30 = student_rows(tenant, filters=last30)
    zero_sessions = (
        occ.filter(status=SessionOccurrence.Status.COMPLETED, start_at__gte=day_start - timedelta(days=6))
        .annotate(attended=Count("attendances", filter=Q(attendances__check_in_at__isnull=False)))
        .filter(attended=0).select_related("session")[:10]
    )
    return {
        "total_students": students.count(),
        "present_now": present_now,
        "today": counts,
        "overall": summarize(tenant, last30),
        "by_center": grouped(tenant, ["batch__center__name"], last30),
        "by_batch": grouped(tenant, ["batch__name"], last30),
        "by_course": grouped(tenant, ["student__course__name"], last30),
        "low_students": sorted([r for r in students_30 if r["percent"] is not None and r["percent"] < threshold],
                               key=lambda r: r["percent"])[:15],
        "exceptions": att.filter(is_flagged=True, trainer_verified__isnull=True).count(),
        "pending_corrections": tenant.attendance_attendancecorrectionrequest_set.filter(status="PENDING").count(),
        "zero_sessions": zero_sessions,
        "needs_reconcile": occ.filter(status=SessionOccurrence.Status.SCHEDULED, finalized_at__isnull=True,
                                      attendance_close_at__lt=now).count(),
        "trend": trend(tenant, Filters(start=today - timedelta(weeks=8), end=today, center_ids=center_ids), "week"),
        "threshold": threshold,
    }
