from django.conf import settings
from django.contrib import messages
from django.contrib.auth import views as auth_views
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect
from django.utils.decorators import method_decorator

from apps.common.crud import TenantCreateView, TenantListView, TenantUpdateView
from apps.common.ratelimit import client_ip, is_limited
from apps.common.roles import Roles
from apps.tenants.models import Tenant

from .forms import LoginForm, OwnPasswordChangeForm, StaffUserForm
from .models import User


class LoginView(auth_views.LoginView):
    template_name = "accounts/login.html"
    authentication_form = LoginForm
    redirect_authenticated_user = True

    def post(self, request, *args, **kwargs):
        if is_limited(f"login:{client_ip(request)}", settings.LOGIN_RATE_LIMIT):
            return HttpResponse("Too many login attempts. Please wait a minute.", status=429)
        return super().post(request, *args, **kwargs)


def tenant_login(request, slug):
    """Branded entry point: /t/<slug>/ remembers the institute and opens its login page."""
    tenant = get_object_or_404(Tenant, slug=slug, is_active=True)
    response = redirect(f"/login/?t={tenant.slug}")
    return response


class PasswordChangeView(auth_views.PasswordChangeView):
    template_name = "common/form.html"
    form_class = OwnPasswordChangeForm
    success_url = "/"

    def form_valid(self, form):
        messages.success(self.request, "Password changed.")
        return super().form_valid(form)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["title"] = "Change password"
        if self.request.user.must_change_password:
            ctx["title"] = "Choose your own password"
            ctx["intro"] = ("You signed in with a temporary password. Enter it once more as the old password, "
                            "then choose a new one that only you know.")
        return ctx


class StaffMixin:
    model = User
    allowed_roles = (Roles.INSTITUTE_ADMIN,)

    def scoped_queryset(self):
        return (
            User.objects.filter(tenant=self.request.tenant)
            .exclude(role=Roles.STUDENT)
            .prefetch_related("centers")
        )


class StaffListView(StaffMixin, TenantListView):
    title = "Staff & trainers"
    columns = (
        ("Name", "display_name"),
        ("Username", "username"),
        ("Role", "get_role_display"),
        ("Centers", "centers"),
        ("Active", "is_active"),
    )
    search_fields = ("username", "first_name", "last_name", "email")
    create_url_name = "accounts:staff_create"
    edit_url_name = "accounts:staff_edit"
    ordering = ("role", "first_name")


class StaffCreateView(StaffMixin, TenantCreateView):
    form_class = StaffUserForm
    title = "New staff member"
    list_url_name = "accounts:staff_list"


class StaffUpdateView(StaffMixin, TenantUpdateView):
    form_class = StaffUserForm
    title = "Edit staff member"
    list_url_name = "accounts:staff_list"
