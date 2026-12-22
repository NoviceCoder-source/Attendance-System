"""Role-based access helpers shared by views, templates and the API."""
from functools import wraps

from django.contrib.auth.mixins import AccessMixin
from django.core.exceptions import PermissionDenied
from django.shortcuts import redirect

from .roles import Roles  # noqa: F401  (re-exported)


def has_role(user, *roles):
    return bool(user and user.is_authenticated and user.role in roles)


def role_allowed(user, roles, tenant):
    """True if ``user`` may use a view restricted to ``roles`` within ``tenant``.

    Platform super admins act as institute admins for the tenant they have
    entered from the platform console; everyone else must hold the role and
    belong to an active tenant.
    """
    if not user.is_authenticated:
        return False
    if user.role == Roles.PLATFORM_ADMIN:
        if Roles.PLATFORM_ADMIN in roles:
            return True
        return Roles.INSTITUTE_ADMIN in roles and tenant is not None
    return user.role in roles and tenant is not None


class RoleRequiredMixin(AccessMixin):
    """Restrict a class-based view to users with one of ``allowed_roles``."""

    allowed_roles = ()

    def dispatch(self, request, *args, **kwargs):
        if not request.user.is_authenticated:
            return self.handle_no_permission()
        if not role_allowed(request.user, self.allowed_roles, request.tenant):
            raise PermissionDenied
        return super().dispatch(request, *args, **kwargs)


def role_required(*roles):
    def decorator(view):
        @wraps(view)
        def wrapper(request, *args, **kwargs):
            if not request.user.is_authenticated:
                return redirect(f"/login/?next={request.path}")
            if not role_allowed(request.user, roles, request.tenant):
                raise PermissionDenied
            return view(request, *args, **kwargs)

        return wrapper

    return decorator


def scoped_center_ids(user):
    """Center ids a user is limited to, or ``None`` when unrestricted in the tenant.

    Institute admins see all centers. Center managers are limited to their
    assigned centers. Coordinators and trainers are limited only if centers
    are assigned to them.
    """
    if user.role in (Roles.INSTITUTE_ADMIN, Roles.PLATFORM_ADMIN):
        return None
    ids = list(user.centers.values_list("id", flat=True))
    if not ids and user.role != Roles.CENTER_MANAGER:
        return None
    return ids
