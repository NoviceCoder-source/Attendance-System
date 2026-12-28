"""REST API for external frontends (optional Vercel UI, WordPress widgets)
and for an external scheduler. Session pages of the main app do not need it.

Authentication: ``Authorization: Token <key>`` (obtain from /api/v1/auth/token/).
"""
import hmac
from datetime import datetime, time, timedelta

from django.conf import settings
from django.core import signing
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import permissions, serializers, status
from rest_framework.authtoken.serializers import AuthTokenSerializer
from rest_framework.authtoken.views import ObtainAuthToken
from rest_framework.decorators import api_view, authentication_classes, permission_classes, throttle_classes
from rest_framework.response import Response
from rest_framework.throttling import AnonRateThrottle, UserRateThrottle

from apps.attendance import services as att
from apps.attendance.models import SessionAttendance
from apps.attendance.qr import InvalidToken, verify_token
from apps.common.ratelimit import client_ip
from apps.common.roles import Roles
from apps.reports import services as reports
from apps.scheduling.models import SessionOccurrence
from apps.scheduling.services import ensure_horizon
from apps.tenants.models import Center, Tenant


class IsStudent(permissions.BasePermission):
    def has_permission(self, request, view):
        return bool(request.user.is_authenticated and request.user.role == Roles.STUDENT and request.user.tenant_id)


class IsTenantManager(permissions.BasePermission):
    def has_permission(self, request, view):
        return bool(request.user.is_authenticated and request.user.role in Roles.MANAGERS and request.user.tenant_id)


class AttendanceThrottle(UserRateThrottle):
    scope = "attendance"


class AuthThrottle(AnonRateThrottle):
    scope = "auth"


class TokenSerializer(AuthTokenSerializer):
    def validate(self, attrs):
        attrs = super().validate(attrs)
        if attrs["user"].must_change_password:
            raise serializers.ValidationError("Change your temporary password in the app first.", code="authorization")
        return attrs


class TokenView(ObtainAuthToken):
    throttle_classes = [AuthThrottle]
    serializer_class = TokenSerializer


class OccurrenceSerializer(serializers.ModelSerializer):
    session = serializers.CharField(source="session.name")
    category = serializers.CharField(source="session.category.name")
    join_url = serializers.CharField(source="session.remote_join_url")
    state = serializers.SerializerMethodField()
    remote_token = serializers.SerializerMethodField()

    class Meta:
        model = SessionOccurrence
        fields = ["id", "session", "category", "start_at", "end_at", "attendance_open_at", "attendance_close_at",
                  "delivery_mode", "status", "state", "join_url", "remote_token"]

    def get_state(self, obj):
        return obj.window_state(timezone.now())

    def get_remote_token(self, obj):
        student = self.context.get("student")
        if student and obj.allows_remote:
            return signing.dumps({"o": obj.pk, "s": student.pk}, salt="remote-attendance")
        return None


class AttendanceSerializer(serializers.ModelSerializer):
    session = serializers.CharField(source="occurrence.session.name")
    start_at = serializers.DateTimeField(source="occurrence.start_at")
    batch = serializers.CharField(source="batch.name", default=None)

    class Meta:
        model = SessionAttendance
        fields = ["id", "session", "start_at", "batch", "status", "mode", "verification_method", "check_in_at", "check_out_at",
                  "attended_minutes", "scheduled_minutes", "is_flagged"]


def _ctx(request):
    return att.ClientContext(ip=client_ip(request) or None, user_agent=request.META.get("HTTP_USER_AGENT", ""),
                             device_id=str(request.data.get("device_id", "")))


def _error(exc):
    return Response({"ok": False, "code": exc.code, "message": exc.message}, status=status.HTTP_400_BAD_REQUEST)


@api_view(["GET"])
def me(request):
    user = request.user
    data = {"id": user.id, "username": user.username, "name": user.display_name, "role": user.role,
            "tenant": user.tenant.slug if user.tenant else None}
    if user.role == Roles.STUDENT:
        data["student_id"] = user.student.student_code
    return Response(data)


@api_view(["GET"])
@authentication_classes([])
@permission_classes([permissions.AllowAny])
def branding(request, slug):
    """Public, non-sensitive branding info for external frontends."""
    tenant = get_object_or_404(Tenant, slug=slug, is_active=True)
    return Response({
        "name": tenant.name, "primary_color": tenant.primary_color, "secondary_color": tenant.secondary_color,
        "logo": request.build_absolute_uri(tenant.logo.url) if tenant.logo else None,
        "login_title": tenant.login_title, "login_message": tenant.login_message, "website": tenant.website,
    })


@api_view(["GET"])
@permission_classes([IsStudent])
def student_sessions(request):
    student = request.user.student
    tz = timezone.get_current_timezone()
    day = timezone.localdate()
    days = min(int(request.GET.get("days", 1)) if str(request.GET.get("days", "1")).isdigit() else 1, 14)
    start = datetime.combine(day, time.min, tz)
    qs = (
        SessionOccurrence.objects.filter(eligibilities__student=student, start_at__gte=start,
                                         start_at__lt=start + timedelta(days=days))
        .select_related("session__category").order_by("start_at")
    )
    return Response(OccurrenceSerializer(qs, many=True, context={"student": student}).data)


@api_view(["GET"])
@permission_classes([IsStudent])
def student_attendance(request):
    from rest_framework.pagination import PageNumberPagination

    qs = SessionAttendance.objects.filter(student=request.user.student).select_related(
        "occurrence__session", "batch").order_by("-occurrence__start_at")
    paginator = PageNumberPagination()
    page = paginator.paginate_queryset(qs, request)
    return paginator.get_paginated_response(AttendanceSerializer(page, many=True).data)


@api_view(["GET"])
@permission_classes([IsStudent])
def student_summary(request):
    return Response(reports.student_summary(request.user.student))


@api_view(["POST"])
@permission_classes([IsStudent])
@throttle_classes([AttendanceThrottle])
def remote_action(request, action):
    student = request.user.student
    try:
        signed = signing.loads(str(request.data.get("token", "")), salt="remote-attendance", max_age=60 * 60 * 6)
        if signed.get("s") != student.pk:
            raise signing.BadSignature
    except signing.BadSignature:
        return Response({"ok": False, "code": "bad_token", "message": "Invalid or expired attendance token."}, status=400)
    occurrence = get_object_or_404(SessionOccurrence, pk=signed["o"], tenant=student.tenant)
    try:
        if action == "check-in":
            record = att.remote_check_in(student, occurrence, _ctx(request))
        elif action == "ping":
            record = att.participation_ping(student, occurrence, _ctx(request))
        elif action == "check-out":
            record = att.check_out(student, occurrence, _ctx(request))
        else:
            return Response(status=404)
    except att.AttendanceError as exc:
        return _error(exc)
    return Response({"ok": True, "attendance": AttendanceSerializer(record).data})


@api_view(["POST"])
@permission_classes([IsStudent])
@throttle_classes([AttendanceThrottle])
def physical_check_in(request):
    """Classroom check-in. With ``qr_token`` it is QR + GPS; institutes using
    GPS-only check-in send ``occurrence_id`` instead."""
    student = request.user.student

    def num(name):
        try:
            return float(request.data.get(name))
        except (TypeError, ValueError):
            return None

    qr_token = str(request.data.get("qr_token", "") or "")
    try:
        if qr_token:
            try:
                occ_id, center_id = verify_token(qr_token, student.tenant.settings.qr_rotation_seconds)
            except InvalidToken as exc:
                return Response({"ok": False, "code": "bad_qr", "message": str(exc)}, status=400)
            occurrence = get_object_or_404(SessionOccurrence, pk=occ_id, tenant=student.tenant)
            center = get_object_or_404(Center, pk=center_id, tenant=student.tenant)
            record = att.physical_check_in(student, occurrence, center, num("latitude"), num("longitude"), num("accuracy"),
                                           _ctx(request))
        else:
            try:
                occ_id = int(request.data.get("occurrence_id"))
            except (TypeError, ValueError):
                return Response({"ok": False, "code": "bad_request", "message": "Send qr_token or occurrence_id."}, status=400)
            occurrence = get_object_or_404(SessionOccurrence, pk=occ_id, tenant=student.tenant)
            record = att.gps_check_in(student, occurrence, num("latitude"), num("longitude"), num("accuracy"), _ctx(request))
    except att.AttendanceError as exc:
        return _error(exc)
    return Response({"ok": True, "attendance": AttendanceSerializer(record).data})


@api_view(["GET"])
@permission_classes([IsTenantManager])
def batch_summary(request):
    tenant = request.user.tenant
    f = reports.Filters(start=timezone.localdate() - timedelta(days=29), end=timezone.localdate())
    return Response(reports.grouped(tenant, ["batch_id", "batch__name"], f))


@api_view(["POST", "GET"])
@authentication_classes([])
@permission_classes([permissions.AllowAny])
def cron_reconcile(request):
    """External scheduler hook (e.g. cron-job.org, GitHub Actions, Render cron).

    Requires header ``X-Cron-Secret`` equal to the CRON_SECRET env var.
    Idempotent: calling it repeatedly is harmless.
    """
    secret = settings.CRON_SECRET
    supplied = request.headers.get("X-Cron-Secret", "")
    if not secret or not hmac.compare_digest(secret, supplied):
        return Response({"detail": "Forbidden"}, status=403)
    finalized = att.reconcile_overdue()
    created = ensure_horizon() if request.GET.get("horizon", "1") == "1" else 0
    reminded = att.send_session_reminders()
    return Response({"finalized": finalized, "generated": created, "reminders": reminded})
