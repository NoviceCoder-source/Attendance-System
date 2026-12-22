from datetime import datetime, time, timedelta

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from apps.academics.models import Batch
from apps.accounts.models import User
from apps.attendance.models import AttendanceStatus
from apps.audit.services import log_action
from apps.common.crud import TenantCreateView, TenantListView, TenantUpdateView
from apps.common.permissions import role_required, scoped_center_ids
from apps.common.roles import Roles
from apps.tenants.models import Center

from . import services
from .forms import CategoryForm, HolidayForm, RescheduleForm, ScheduleForm, SessionForm, SubstituteForm
from .models import Holiday, Session, SessionCategory, SessionOccurrence, SessionSchedule

SCHEDULERS = tuple(Roles.SCHEDULERS)


def sessions_for(request):
    qs = Session.objects.filter(tenant=request.tenant)
    ids = scoped_center_ids(request.user)
    if ids is not None:
        qs = qs.filter(Q(session_centers__center_id__in=ids) | Q(session_batches__batch__center_id__in=ids)).distinct()
    return qs


def occurrences_for(request):
    qs = SessionOccurrence.objects.filter(tenant=request.tenant)
    ids = scoped_center_ids(request.user)
    if ids is not None:
        qs = qs.filter(Q(session__session_centers__center_id__in=ids) | Q(session__session_batches__batch__center_id__in=ids)).distinct()
    return qs


# ------------------------------------------------------------------ categories / holidays
class CategoryListView(TenantListView):
    model = SessionCategory
    title = "Session categories"
    columns = (("Name", "name"), ("Active", "is_active"))
    create_url_name = "scheduling:category_create"
    edit_url_name = "scheduling:category_edit"


class CategoryCreateView(TenantCreateView):
    model = SessionCategory
    form_class = CategoryForm
    title = "New category"
    list_url_name = "scheduling:category_list"


class CategoryUpdateView(TenantUpdateView):
    model = SessionCategory
    form_class = CategoryForm
    title = "Edit category"
    list_url_name = "scheduling:category_list"


class HolidayListView(TenantListView):
    model = Holiday
    title = "Holiday calendar"
    columns = (("Date", "date"), ("Holiday", "name"), ("Center", lambda h: h.center or "All centers"))
    create_url_name = "scheduling:holiday_create"
    edit_url_name = "scheduling:holiday_edit"
    select_related = ("center",)
    ordering = ("-date",)


class HolidayCreateView(TenantCreateView):
    model = Holiday
    form_class = HolidayForm
    title = "New holiday"
    list_url_name = "scheduling:holiday_list"

    def form_valid(self, form):
        response = super().form_valid(form)
        cancelled = services.apply_holiday(self.object, request=self.request)
        if cancelled:
            messages.info(self.request, f"{cancelled} scheduled session(s) on that day were cancelled.")
        return response


class HolidayUpdateView(TenantUpdateView):
    model = Holiday
    form_class = HolidayForm
    title = "Edit holiday"
    list_url_name = "scheduling:holiday_list"


# ------------------------------------------------------------------ sessions
class SessionListView(TenantListView):
    model = Session
    title = "Sessions"
    columns = (
        ("Session", "name"), ("Category", "category.name"), ("Mode", "get_delivery_mode_display"),
        ("Trainer", "trainer"), ("Batches", "batches"), ("Centers", "centers"), ("Status", "get_status_display"),
    )
    search_fields = ("name", "category__name")
    create_url_name = "scheduling:session_create"
    detail_url_name = "scheduling:session_detail"
    select_related = ("category", "trainer")
    prefetch_related = ("batches", "centers")

    def scoped_queryset(self):
        return sessions_for(self.request).select_related(*self.select_related).prefetch_related(*self.prefetch_related)


@role_required(*SCHEDULERS)
def session_create(request):
    form = SessionForm(request.POST or None, tenant=request.tenant, user=request.user, prefix="s")
    sform = ScheduleForm(request.POST or None, tenant=request.tenant, user=request.user, prefix="r")
    if request.method == "POST" and form.is_valid() and sform.is_valid():
        try:
            with transaction.atomic():
                session = form.save()
                schedule = sform.save(commit=False)
                schedule.session = session
                schedule.tenant = request.tenant
                schedule.full_clean()
                schedule.save()
        except ValidationError as exc:
            sform.add_error(None, exc)
        else:
            counts = services.sync_session(session)
            log_action(request, "create", session)
            messages.success(request, f"Session created with {counts['created']} upcoming occurrence(s).")
            return redirect("scheduling:session_detail", pk=session.pk)
    return render(request, "scheduling/session_form.html", {"form": form, "sform": sform, "title": "New session"})


@role_required(*SCHEDULERS)
def session_edit(request, pk):
    session = get_object_or_404(sessions_for(request), pk=pk)
    form = SessionForm(request.POST or None, instance=session, tenant=request.tenant, user=request.user, prefix="s")
    if request.method == "POST" and form.is_valid():
        form.save()
        counts = services.sync_session(session)
        services.refresh_upcoming_for_session(session)
        log_action(request, "update", session, changes={k: str(form.cleaned_data[k]) for k in form.changed_data})
        messages.success(request, f"Session updated ({counts['updated']} upcoming occurrence(s) adjusted).")
        return redirect("scheduling:session_detail", pk=pk)
    return render(request, "scheduling/session_form.html", {"form": form, "title": f"Edit {session}"})


@role_required(*Roles.MANAGERS)
def session_detail(request, pk):
    session = get_object_or_404(
        sessions_for(request).select_related("category", "trainer").prefetch_related("batches__course", "centers"), pk=pk
    )
    now = timezone.now()
    upcoming = (
        session.occurrences.filter(end_at__gte=now - timedelta(days=1))
        .select_related("trainer").annotate(n_eligible=Count("eligibilities", distinct=True))[:30]
    )
    past = session.occurrences.filter(end_at__lt=now - timedelta(days=1)).order_by("-start_at").annotate(
        n_present=Count("attendances", filter=Q(attendances__status__in=[AttendanceStatus.PRESENT, AttendanceStatus.LATE]), distinct=True),
        n_eligible=Count("eligibilities", distinct=True),
    )[:15]
    return render(request, "scheduling/session_detail.html", {
        "session": session, "schedules": session.schedules.all(), "upcoming": upcoming, "past": past,
    })


@role_required(*SCHEDULERS)
def schedule_form(request, session_pk, pk=None):
    session = get_object_or_404(sessions_for(request), pk=session_pk)
    instance = get_object_or_404(session.schedules, pk=pk) if pk else None
    form = ScheduleForm(request.POST or None, instance=instance, tenant=request.tenant, user=request.user, session=session)
    if request.method == "POST" and form.is_valid():
        schedule = form.save(commit=False)
        schedule.tenant = request.tenant
        schedule.session = session
        try:
            schedule.full_clean()
        except ValidationError as exc:
            form.add_error(None, exc)
        else:
            schedule.save()
            counts = services.sync_schedule(schedule)
            log_action(request, "update" if pk else "create", schedule)
            messages.success(request, f"Schedule saved: {counts['created']} created, {counts['updated']} updated, "
                                      f"{counts['deleted']} removed.")
            return redirect("scheduling:session_detail", pk=session.pk)
    return render(request, "common/form.html", {
        "form": form, "title": f"Schedule for {session}",
        "cancel_url": reverse("scheduling:session_detail", args=[session.pk]),
    })


# ------------------------------------------------------------------ occurrences
@role_required(*Roles.MANAGERS)
def occurrence_detail(request, pk):
    occ = get_object_or_404(occurrences_for(request).select_related("session__category", "trainer", "schedule"), pk=pk)
    can_edit = request.user.role in Roles.SCHEDULERS or request.user.role == Roles.PLATFORM_ADMIN
    reschedule_form = RescheduleForm(initial={
        "start_at": timezone.localtime(occ.start_at).strftime("%Y-%m-%dT%H:%M"),
        "end_at": timezone.localtime(occ.end_at).strftime("%Y-%m-%dT%H:%M"),
    })
    substitute_form = SubstituteForm(tenant=request.tenant, initial={"trainer": occ.trainer_id})
    if request.method == "POST" and can_edit:
        action = request.POST.get("action")
        try:
            if action == "reschedule":
                reschedule_form = RescheduleForm(request.POST)
                if reschedule_form.is_valid():
                    d = reschedule_form.cleaned_data
                    services.reschedule_occurrence(occ, d["start_at"], d["end_at"], request=request, reason=d["reason"])
                    messages.success(request, "Session rescheduled; students were notified.")
                    return redirect("scheduling:occurrence_detail", pk=pk)
            elif action == "cancel":
                services.cancel_occurrence(occ, request=request, reason=request.POST.get("reason", ""))
                messages.success(request, "Session cancelled. It will not count towards attendance.")
                return redirect("scheduling:occurrence_detail", pk=pk)
            elif action == "restore":
                services.restore_occurrence(occ, request=request)
                messages.success(request, "Session restored.")
                return redirect("scheduling:occurrence_detail", pk=pk)
            elif action == "substitute":
                substitute_form = SubstituteForm(request.POST, tenant=request.tenant)
                if substitute_form.is_valid():
                    services.substitute_trainer(occ, substitute_form.cleaned_data["trainer"], request=request,
                                                reason=substitute_form.cleaned_data["reason"])
                    messages.success(request, "Trainer substituted for this occurrence only.")
                    return redirect("scheduling:occurrence_detail", pk=pk)
            elif action == "refresh":
                added, removed = services.refresh_eligibility(occ)
                messages.info(request, f"Eligibility refreshed: +{added} / -{removed}.")
                return redirect("scheduling:occurrence_detail", pk=pk)
        except ValueError as exc:
            messages.error(request, str(exc))
    eligibility = occ.eligibilities.select_related("student", "batch").order_by("student__full_name")
    attendance = {a.student_id: a for a in occ.attendances.all()}
    rows = [(e, attendance.get(e.student_id)) for e in eligibility]
    return render(request, "scheduling/occurrence_detail.html", {
        "occ": occ, "rows": rows, "can_edit": can_edit, "reschedule_form": reschedule_form,
        "substitute_form": substitute_form, "now": timezone.now(),
        "centers": occ.session.centers.all(),
    })


@role_required(*Roles.MANAGERS, Roles.TRAINER)
def calendar_view(request):
    """Week/period timetable with filters for center, batch, trainer and category."""
    today = timezone.localdate()
    try:
        start = datetime.strptime(request.GET.get("start", ""), "%Y-%m-%d").date()
    except ValueError:
        start = today - timedelta(days=today.weekday())
    days = int(request.GET.get("days", 7)) if request.GET.get("days", "7").isdigit() else 7
    days = max(1, min(days, 31))
    end = start + timedelta(days=days)
    tz = timezone.get_current_timezone()
    qs = occurrences_for(request) if request.user.role != Roles.TRAINER else SessionOccurrence.objects.filter(
        tenant=request.tenant, trainer=request.user)
    qs = qs.filter(start_at__gte=datetime.combine(start, time.min, tz), start_at__lt=datetime.combine(end, time.min, tz))
    filters = {k: request.GET.get(k, "") for k in ("center", "batch", "trainer", "category")}
    if filters["center"]:
        qs = qs.filter(session__session_centers__center_id=filters["center"])
    if filters["batch"]:
        qs = qs.filter(session__session_batches__batch_id=filters["batch"])
    if filters["trainer"]:
        qs = qs.filter(trainer_id=filters["trainer"])
    if filters["category"]:
        qs = qs.filter(session__category_id=filters["category"])
    qs = qs.select_related("session__category", "trainer").prefetch_related("session__batches", "session__centers").distinct()
    by_day = {start + timedelta(days=i): [] for i in range(days)}
    for occ in qs.order_by("start_at"):
        by_day.setdefault(timezone.localtime(occ.start_at).date(), []).append(occ)
    return render(request, "scheduling/calendar.html", {
        "by_day": sorted(by_day.items()), "start": start, "days": days,
        "prev": start - timedelta(days=days), "next": end, "today": today, "filters": filters,
        "centers": Center.objects.for_tenant(request.tenant),
        "batches": Batch.objects.for_tenant(request.tenant).filter(is_active=True),
        "trainers": User.objects.filter(tenant=request.tenant, role=Roles.TRAINER),
        "categories": SessionCategory.objects.for_tenant(request.tenant),
    })
