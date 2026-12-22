import json
import zoneinfo
from datetime import datetime, time, timedelta

from django.contrib import messages
from django.core import signing
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import Q
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST

from apps.academics.models import Student
from apps.common.permissions import role_required, scoped_center_ids
from apps.common.ratelimit import client_ip, ratelimit
from apps.common.roles import Roles
from apps.notifications.models import Notification
from apps.notifications.services import notify_many
from apps.scheduling.models import SessionOccurrence
from apps.tenants.models import Center

from . import services
from .forms import CorrectionRequestForm, DiscrepancyForm, OverrideForm
from .models import AttendanceCorrectionRequest, AttendanceStatus, SessionAttendance
from .qr import InvalidToken, make_token, qr_svg, verify_token

SCAN_SESSION_KEY = "pending_qr_scan"
SCAN_VALID_SECONDS = 120  # time allowed between a valid scan and the GPS submission


def _ctx(request, payload=None):
    payload = payload or {}
    return services.ClientContext(
        ip=client_ip(request) or None,
        user_agent=request.META.get("HTTP_USER_AGENT", ""),
        device_id=str(payload.get("device_id") or request.POST.get("device_id") or ""),
    )


def _payload(request):
    if request.content_type == "application/json":
        try:
            return json.loads(request.body or "{}")
        except ValueError:
            return {}
    return request.POST


def _float(value):
    try:
        return float(value) if value not in (None, "") else None
    except (TypeError, ValueError):
        return None


def _student(request):
    try:
        return request.user.student
    except Student.DoesNotExist:
        raise PermissionDenied


def _err(exc, status=400):
    return JsonResponse({"ok": False, "code": exc.code, "message": exc.message}, status=status)


def _day_bounds(day):
    tz = timezone.get_current_timezone()
    return datetime.combine(day, time.min, tz), datetime.combine(day + timedelta(days=1), time.min, tz)


# ------------------------------------------------------------------ student
@role_required(Roles.STUDENT)
def student_dashboard(request):
    from apps.reports.services import student_breakdowns, student_summary

    student = _student(request)
    now = timezone.now()
    start, end = _day_bounds(timezone.localdate())
    mine = SessionOccurrence.objects.filter(eligibilities__student=student).select_related("session__category")
    today = list(mine.filter(start_at__gte=start, start_at__lt=end).order_by("start_at"))
    upcoming = mine.filter(start_at__gte=end, start_at__lt=end + timedelta(days=7),
                           status=SessionOccurrence.Status.SCHEDULED).order_by("start_at")[:10]
    records = {a.occurrence_id: a for a in SessionAttendance.objects.filter(student=student, occurrence__in=[o.id for o in today])}
    cards = [{"occ": o, "att": records.get(o.id), "state": o.window_state(now)} for o in today]
    return render(request, "attendance/student_dashboard.html", {
        "student": student, "cards": cards, "upcoming": upcoming, "summary": student_summary(student),
        "breakdowns": student_breakdowns(student), "now": now,
        "gps_only": request.tenant.settings.physical_check_in_method == "GPS_ONLY",
    })


@role_required(Roles.STUDENT)
def student_history(request):
    student = _student(request)
    qs = SessionAttendance.objects.filter(student=student).select_related("occurrence__session__category", "batch").order_by("-occurrence__start_at")
    status = request.GET.get("status")
    if status in AttendanceStatus.values:
        qs = qs.filter(status=status)
    page = Paginator(qs, 25).get_page(request.GET.get("page"))
    return render(request, "attendance/student_history.html", {"page": page, "statuses": AttendanceStatus.choices, "status": status})


@role_required(Roles.STUDENT)
def student_corrections(request):
    student = _student(request)
    form = CorrectionRequestForm(request.POST or None, student=student)
    if request.method == "POST" and form.is_valid():
        correction = form.save(commit=False)
        correction.tenant = student.tenant
        correction.student = student
        correction.requested_by = request.user
        correction.attendance = SessionAttendance.objects.filter(occurrence=correction.occurrence, student=student).first()
        correction.save()
        messages.success(request, "Correction request submitted.")
        return redirect("attendance:student_corrections")
    items = student.correction_requests.select_related("occurrence__session").order_by("-created_at")[:50]
    return render(request, "attendance/student_corrections.html", {"form": form, "items": items})


@role_required(Roles.STUDENT)
def scan_page(request):
    """In-app scanner (uses the browser's BarcodeDetector when available)."""
    return render(request, "attendance/scan.html")


@never_cache
@role_required(Roles.STUDENT)
def scan_token(request, token):
    """Target URL encoded in the classroom QR. Validates freshness, then asks for GPS."""
    student = _student(request)
    policy = request.tenant.settings
    try:
        occ_id, center_id = verify_token(token, policy.qr_rotation_seconds)
    except InvalidToken as exc:
        return render(request, "attendance/scan_result.html", {"ok": False, "message": str(exc)}, status=400)
    occurrence = SessionOccurrence.objects.filter(pk=occ_id, tenant=request.tenant).select_related("session").first()
    center = Center.objects.filter(pk=center_id, tenant=request.tenant).first()
    if occurrence is None or center is None:
        return render(request, "attendance/scan_result.html", {"ok": False, "message": "This QR code is not for your institute."}, status=400)
    request.session[SCAN_SESSION_KEY] = {"o": occ_id, "c": center_id, "at": timezone.now().timestamp()}
    return render(request, "attendance/scan_confirm.html", {"occ": occurrence, "center": center, "student": student})


@require_POST
@ratelimit()
@role_required(Roles.STUDENT)
def checkin_physical(request):
    student = _student(request)
    data = _payload(request)
    pending = request.session.get(SCAN_SESSION_KEY)
    if not pending or timezone.now().timestamp() - pending["at"] > SCAN_VALID_SECONDS:
        return JsonResponse({"ok": False, "code": "scan_expired", "message": "Scan expired. Please scan the classroom QR code again."}, status=400)
    occurrence = get_object_or_404(SessionOccurrence.objects.select_related("session", "tenant"), pk=pending["o"], tenant=request.tenant)
    center = get_object_or_404(Center, pk=pending["c"], tenant=request.tenant)
    try:
        attendance = services.physical_check_in(
            student, occurrence, center, _float(data.get("latitude")), _float(data.get("longitude")),
            _float(data.get("accuracy")), _ctx(request, data), client_mock_flag=str(data.get("mocked", "")).lower() == "true",
        )
    except services.AttendanceError as exc:
        return _err(exc)
    request.session.pop(SCAN_SESSION_KEY, None)
    return JsonResponse({"ok": True, "status": attendance.get_status_display(), "flagged": attendance.is_flagged,
                         "message": f"Checked in at {timezone.localtime(attendance.check_in_at):%H:%M} – {attendance.get_status_display()}."})


@require_POST
@ratelimit()
@role_required(Roles.STUDENT)
def checkin_gps(request, pk):
    """GPS-only classroom check-in (institutes with physical_check_in_method = GPS_ONLY)."""
    student = _student(request)
    data = _payload(request)
    occurrence = get_object_or_404(SessionOccurrence.objects.select_related("session", "tenant"), pk=pk, tenant=request.tenant)
    try:
        attendance = services.gps_check_in(
            student, occurrence, _float(data.get("latitude")), _float(data.get("longitude")), _float(data.get("accuracy")),
            _ctx(request, data), client_mock_flag=str(data.get("mocked", "")).lower() == "true",
        )
    except services.AttendanceError as exc:
        return _err(exc)
    return JsonResponse({"ok": True, "status": attendance.get_status_display(), "flagged": attendance.is_flagged,
                         "message": f"Checked in at {timezone.localtime(attendance.check_in_at):%H:%M} – {attendance.get_status_display()}."})


@never_cache
@role_required(Roles.STUDENT)
def remote_page(request, pk):
    student = _student(request)
    occurrence = get_object_or_404(
        SessionOccurrence.objects.select_related("session").filter(eligibilities__student=student), pk=pk, tenant=request.tenant
    )
    attendance = SessionAttendance.objects.filter(occurrence=occurrence, student=student).first()
    token = signing.dumps({"o": occurrence.pk, "s": student.pk}, salt="remote-attendance")
    return render(request, "attendance/remote.html", {
        "occ": occurrence, "att": attendance, "token": token, "now": timezone.now(),
        "ping_minutes": request.tenant.settings.remote_ping_interval_minutes,
    })


def _remote_occurrence(request, student, data):
    try:
        signed = signing.loads(str(data.get("token", "")), salt="remote-attendance", max_age=60 * 60 * 6)
    except signing.BadSignature:
        raise services.AttendanceError("Your attendance page expired. Reload it and try again.", "bad_token")
    if signed.get("s") != student.pk:
        raise services.AttendanceError("This attendance link belongs to another student.", "bad_token")
    return get_object_or_404(SessionOccurrence.objects.select_related("session", "tenant"), pk=signed["o"], tenant=request.tenant)


@require_POST
@ratelimit()
@role_required(Roles.STUDENT)
def remote_action(request, action):
    student = _student(request)
    data = _payload(request)
    try:
        occurrence = _remote_occurrence(request, student, data)
        ctx = _ctx(request, data)
        if action == "check-in":
            att = services.remote_check_in(student, occurrence, ctx)
            message = f"Checked in remotely at {timezone.localtime(att.check_in_at):%H:%M} – {att.get_status_display()}."
        elif action == "ping":
            att = services.participation_ping(student, occurrence, ctx)
            message = f"Participation confirmed at {timezone.localtime(att.last_participation_at):%H:%M}."
        elif action == "check-out":
            att = services.check_out(student, occurrence, ctx, _float(data.get("latitude")), _float(data.get("longitude")),
                                     _float(data.get("accuracy")))
            message = f"Checked out. {att.attended_minutes} minute(s) recorded."
        else:
            raise Http404
    except services.AttendanceError as exc:
        return _err(exc)
    return JsonResponse({"ok": True, "message": message})


@require_POST
@ratelimit()
@role_required(Roles.STUDENT)
def physical_checkout(request, pk):
    student = _student(request)
    data = _payload(request)
    occurrence = get_object_or_404(SessionOccurrence, pk=pk, tenant=request.tenant)
    try:
        att = services.check_out(student, occurrence, _ctx(request, data), _float(data.get("latitude")),
                                 _float(data.get("longitude")), _float(data.get("accuracy")))
    except services.AttendanceError as exc:
        return _err(exc)
    return JsonResponse({"ok": True, "message": f"Checked out at {timezone.localtime(att.check_out_at):%H:%M}."})


# ------------------------------------------------------------------ classroom display (no login)
def _display_center(key):
    center = Center.objects.filter(display_key=key, is_active=True, tenant__is_active=True).select_related("tenant").first()
    if center is None:
        raise Http404
    return center


def _open_physical_occurrences(center, now):
    return (
        SessionOccurrence.objects.filter(
            tenant=center.tenant, session__session_centers__center=center, status=SessionOccurrence.Status.SCHEDULED,
            finalized_at__isnull=True, attendance_open_at__lte=now, end_at__gte=now,
            delivery_mode__in=["PHYSICAL", "HYBRID"],
        ).select_related("session").order_by("start_at").distinct()
    )


@never_cache
def display(request, key):
    """Full-screen, auto-refreshing QR page for a classroom screen. Shows no student data."""
    center = _display_center(key)
    return render(request, "attendance/display.html", {"center": center, "tenant": center.tenant,
                                                       "rotation": center.tenant.settings.qr_rotation_seconds})


@never_cache
def display_feed(request, key):
    center = _display_center(key)
    now = timezone.now()
    rotation = center.tenant.settings.qr_rotation_seconds
    tz = zoneinfo.ZoneInfo(center.tz_name)
    items = []
    for occ in _open_physical_occurrences(center, now)[:4]:
        token = make_token(occ.pk, center.pk, rotation)
        url = request.build_absolute_uri(reverse("attendance:scan_token", args=[token]))
        items.append({"name": occ.session.name, "start": f"{timezone.localtime(occ.start_at, tz):%H:%M}",
                      "end": f"{timezone.localtime(occ.end_at, tz):%H:%M}", "svg": qr_svg(url)})
    next_occ = (
        SessionOccurrence.objects.filter(tenant=center.tenant, session__session_centers__center=center,
                                         status=SessionOccurrence.Status.SCHEDULED, attendance_open_at__gt=now,
                                         delivery_mode__in=["PHYSICAL", "HYBRID"])
        .select_related("session").order_by("attendance_open_at").first()
    )
    seconds_left = rotation - (int(now.timestamp()) % rotation)
    return JsonResponse({
        "items": items, "refresh_in": seconds_left, "server_time": f"{timezone.localtime(now, tz):%H:%M:%S}",
        "next": {"name": next_occ.session.name, "opens": f"{timezone.localtime(next_occ.attendance_open_at, tz):%a %H:%M}"} if next_occ else None,
    })


# ------------------------------------------------------------------ trainer
@role_required(Roles.TRAINER, *Roles.MANAGERS)
def trainer_dashboard(request):
    start, end = _day_bounds(timezone.localdate())
    occurrences = list(
        SessionOccurrence.objects.filter(tenant=request.tenant, trainer=request.user, start_at__gte=start, start_at__lt=end)
        .select_related("session__category").prefetch_related("session__batches", "session__centers").order_by("start_at")
    )
    counts = services.live_counts([o.id for o in occurrences])
    flagged = (
        SessionAttendance.objects.filter(occurrence__in=[o.id for o in occurrences], is_flagged=True, trainer_verified__isnull=True)
        .select_related("student", "occurrence__session")
    )
    now = timezone.now()
    return render(request, "attendance/trainer_dashboard.html", {
        "items": [(o, counts[o.id], o.window_state(now)) for o in occurrences], "flagged": flagged,
        "discrepancy_form": DiscrepancyForm(occurrences=occurrences),
    })


def _trainer_occurrence(request, pk):
    qs = SessionOccurrence.objects.filter(tenant=request.tenant)
    if request.user.role == Roles.TRAINER:
        qs = qs.filter(trainer=request.user)
    return get_object_or_404(qs, pk=pk)


@role_required(Roles.TRAINER, *Roles.MANAGERS)
def trainer_live(request, pk):
    """HTMX fragment: live counts and roster for one occurrence."""
    occ = _trainer_occurrence(request, pk)
    counts = services.live_counts([occ.id])[occ.id]
    roster = occ.eligibilities.select_related("student", "batch").order_by("student__full_name")
    attendance = {a.student_id: a for a in occ.attendances.all()}
    rows = [(e, attendance.get(e.student_id)) for e in roster]
    return render(request, "attendance/_live.html", {"occ": occ, "counts": counts, "rows": rows})


@require_POST
@role_required(Roles.TRAINER, *Roles.MANAGERS)
def trainer_verify(request, pk):
    qs = SessionAttendance.objects.filter(tenant=request.tenant)
    if request.user.role == Roles.TRAINER:
        qs = qs.filter(occurrence__trainer=request.user)
    attendance = get_object_or_404(qs, pk=pk)
    approve = request.POST.get("decision") == "approve"
    services.trainer_review(attendance, request.user, approve, request.POST.get("note", ""), request=request)
    if request.headers.get("HX-Request"):
        label = "Confirmed" if approve else "Rejected – marked absent"
        return HttpResponse(f'<span class="badge text-bg-{"success" if approve else "danger"}">{label}</span>')
    messages.success(request, "Review saved.")
    return redirect(request.POST.get("next") or "attendance:trainer_dashboard")


@require_POST
@role_required(Roles.TRAINER, *Roles.MANAGERS)
def report_discrepancy(request):
    start, end = _day_bounds(timezone.localdate())
    occs = SessionOccurrence.objects.filter(tenant=request.tenant, trainer=request.user, start_at__gte=start - timedelta(days=7), start_at__lt=end)
    form = DiscrepancyForm(request.POST, occurrences=occs)
    if form.is_valid():
        occ = form.cleaned_data["occurrence"]
        from apps.audit.services import log_action
        from apps.accounts.models import User

        log_action(request, "discrepancy_report", occ, reason=form.cleaned_data["details"])
        admins = User.objects.filter(tenant=request.tenant, role__in=[Roles.INSTITUTE_ADMIN, Roles.COORDINATOR], is_active=True)
        notify_many(list(admins), Notification.Kind.DISCREPANCY, f"Discrepancy reported: {occ.session.name}",
                    f"{request.user.display_name}: {form.cleaned_data['details']}",
                    link=reverse("scheduling:occurrence_detail", args=[occ.pk]), tenant=request.tenant)
        messages.success(request, "Discrepancy reported to the coordinators.")
    else:
        messages.error(request, "Please choose a session and describe the problem.")
    return redirect("attendance:trainer_dashboard")


# ------------------------------------------------------------------ staff: exceptions / corrections / overrides
def _scoped_attendance(request):
    qs = SessionAttendance.objects.filter(tenant=request.tenant)
    ids = scoped_center_ids(request.user)
    if ids is not None:
        qs = qs.filter(Q(batch__center_id__in=ids) | Q(center_id__in=ids))
    return qs


@role_required(*Roles.MANAGERS)
def exceptions(request):
    flagged = (
        _scoped_attendance(request).filter(is_flagged=True, trainer_verified__isnull=True)
        .select_related("student", "occurrence__session", "batch").order_by("-occurrence__start_at")
    )
    page = Paginator(flagged, 30).get_page(request.GET.get("page"))
    return render(request, "attendance/exceptions.html", {"page": page})


@role_required(*Roles.SCHEDULERS)
def corrections(request):
    status = request.GET.get("status", "PENDING")
    qs = AttendanceCorrectionRequest.objects.filter(tenant=request.tenant).select_related(
        "student", "occurrence__session", "attendance", "requested_by", "reviewed_by")
    ids = scoped_center_ids(request.user)
    if ids is not None:
        qs = qs.filter(student__center_id__in=ids)
    if status in AttendanceCorrectionRequest.Status.values:
        qs = qs.filter(status=status)
    page = Paginator(qs, 30).get_page(request.GET.get("page"))
    return render(request, "attendance/corrections.html", {"page": page, "status": status,
                                                           "statuses": AttendanceCorrectionRequest.Status.choices})


@require_POST
@role_required(*Roles.SCHEDULERS)
def correction_review(request, pk):
    correction = get_object_or_404(AttendanceCorrectionRequest.objects.filter(tenant=request.tenant), pk=pk)
    approve = request.POST.get("decision") == "approve"
    try:
        services.review_correction(correction, request.user, approve, request.POST.get("note", ""), request=request)
    except services.AttendanceError as exc:
        messages.error(request, exc.message)
    else:
        messages.success(request, "Request " + ("approved" if approve else "rejected") + ".")
    return redirect(request.POST.get("next") or "attendance:corrections")


@require_POST
@role_required(*Roles.SCHEDULERS)
def override(request, occurrence_pk, student_pk):
    occ = get_object_or_404(SessionOccurrence.objects.filter(tenant=request.tenant), pk=occurrence_pk)
    student = get_object_or_404(Student.objects.filter(tenant=request.tenant), pk=student_pk)
    form = OverrideForm(request.POST)
    if form.is_valid():
        try:
            services.override_attendance(occ, student, form.cleaned_data["status"], request.user,
                                         form.cleaned_data["reason"], request=request)
            messages.success(request, f"Attendance for {student.full_name} set to {form.cleaned_data['status'].title()}.")
        except services.AttendanceError as exc:
            messages.error(request, exc.message)
    else:
        messages.error(request, "Choose a status and give a reason.")
    return redirect("scheduling:occurrence_detail", pk=occ.pk)
