from django.contrib import messages
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from apps.audit.services import log_action
from apps.common.crud import TenantCreateView, TenantListView, TenantUpdateView
from apps.common.permissions import role_required
from apps.common.roles import Roles

from .forms import BrandingForm, CenterForm, TenantCreateForm, TenantForm, TenantSettingsForm
from .middleware import SESSION_KEY
from .models import Center, Tenant

# ------------------------------------------------------------------ platform console


@role_required(Roles.PLATFORM_ADMIN)
def tenant_list(request):
    tenants = Tenant.objects.annotate(
        n_users=Count("users", distinct=True),
        n_students=Count("users", filter=Q(users__role=Roles.STUDENT), distinct=True),
    ).order_by("name")
    return render(request, "tenants/tenant_list.html", {"tenants": tenants})


@role_required(Roles.PLATFORM_ADMIN)
def tenant_create(request):
    form = TenantCreateForm(request.POST or None, request.FILES or None)
    if request.method == "POST" and form.is_valid():
        tenant = form.save()
        log_action(request, "create", tenant, tenant=tenant)
        messages.success(request, f"Institute '{tenant}' created with its first admin.")
        return redirect("tenants:tenant_list")
    return render(request, "common/form.html", {"form": form, "title": "New institute", "multipart": True,
                                                "cancel_url": reverse("tenants:tenant_list")})


@role_required(Roles.PLATFORM_ADMIN)
def tenant_edit(request, pk):
    tenant = get_object_or_404(Tenant, pk=pk)
    form = TenantForm(request.POST or None, request.FILES or None, instance=tenant)
    if request.method == "POST" and form.is_valid():
        form.save()
        log_action(request, "update", tenant, changes={k: str(form.cleaned_data[k]) for k in form.changed_data}, tenant=tenant)
        messages.success(request, "Institute updated.")
        return redirect("tenants:tenant_list")
    return render(request, "common/form.html", {"form": form, "title": f"Edit {tenant}", "multipart": True,
                                                "cancel_url": reverse("tenants:tenant_list")})


@require_POST
@role_required(Roles.PLATFORM_ADMIN)
def tenant_enter(request, pk):
    tenant = get_object_or_404(Tenant, pk=pk)
    request.session[SESSION_KEY] = tenant.pk
    messages.info(request, f"You are now managing {tenant}.")
    return redirect("reports:dashboard")


@role_required(Roles.PLATFORM_ADMIN)
def tenant_exit(request):
    request.session.pop(SESSION_KEY, None)
    return redirect("tenants:tenant_list")


# ------------------------------------------------------------------ institute settings


@role_required(Roles.INSTITUTE_ADMIN)
def branding(request):
    tenant = request.tenant
    form = BrandingForm(request.POST or None, request.FILES or None, instance=tenant)
    if request.method == "POST" and form.is_valid():
        form.save()
        log_action(request, "update_branding", tenant, changes={k: str(form.cleaned_data[k]) for k in form.changed_data})
        messages.success(request, "Branding saved.")
        return redirect("tenants:branding")
    return render(request, "common/form.html", {"form": form, "title": "Institute branding", "multipart": True})


@role_required(Roles.INSTITUTE_ADMIN)
def attendance_settings(request):
    obj = request.tenant.settings
    form = TenantSettingsForm(request.POST or None, instance=obj)
    if request.method == "POST" and form.is_valid():
        form.save()
        log_action(request, "update_settings", obj, changes={k: str(form.cleaned_data[k]) for k in form.changed_data})
        messages.success(request, "Attendance settings saved. New rules apply to sessions generated from now on.")
        return redirect("tenants:settings")
    return render(request, "common/form.html", {"form": form, "title": "Attendance settings"})


# ------------------------------------------------------------------ centers


class CenterMixin:
    model = Center
    center_lookup = "id"


class CenterListView(CenterMixin, TenantListView):
    title = "Centers"
    columns = (
        ("Name", "name"),
        ("Code", "code"),
        ("Geofence (m)", "geofence_radius_m"),
        ("GPS set", "has_geofence"),
        ("Active", "is_active"),
    )
    search_fields = ("name", "code")
    create_url_name = "tenants:center_create"
    detail_url_name = "tenants:center_detail"


class CenterCreateView(CenterMixin, TenantCreateView):
    form_class = CenterForm
    title = "New center"
    list_url_name = "tenants:center_list"
    allowed_roles = (Roles.INSTITUTE_ADMIN,)


class CenterUpdateView(CenterMixin, TenantUpdateView):
    form_class = CenterForm
    title = "Edit center"
    list_url_name = "tenants:center_list"


@role_required(*Roles.MANAGERS)
def center_detail(request, pk):
    view = CenterListView()
    view.request = request
    center = get_object_or_404(view.scoped_queryset(), pk=pk)
    display_url = request.build_absolute_uri(reverse("attendance:display", args=[center.display_key]))
    batches = center.batches.select_related("course").annotate(
        n_students=Count("enrollments", filter=Q(enrollments__status="ACTIVE"))
    )
    return render(request, "tenants/center_detail.html", {"center": center, "display_url": display_url, "batches": batches})


@require_POST
@role_required(Roles.INSTITUTE_ADMIN)
def center_rotate_key(request, pk):
    center = get_object_or_404(Center.objects.for_tenant(request.tenant), pk=pk)
    center.rotate_display_key()
    log_action(request, "rotate_display_key", center)
    messages.success(request, "Classroom display link changed. Update the classroom screens.")
    return redirect("tenants:center_detail", pk=pk)
