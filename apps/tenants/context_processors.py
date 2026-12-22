from apps.common.roles import Roles


def branding(request):
    """Expose the current tenant's branding and navigation flags to every template."""
    tenant = getattr(request, "tenant", None)
    user = getattr(request, "user", None)
    unread = 0
    role = None
    if user is not None and user.is_authenticated:
        unread = user.notifications.filter(is_read=False).count()
        role = user.role
    acting_admin = role == Roles.INSTITUTE_ADMIN or (role == Roles.PLATFORM_ADMIN and tenant is not None)
    return {
        "tenant": tenant,
        "brand_name": tenant.name if tenant else "Attendance",
        "brand_primary": tenant.primary_color if tenant else "#1f4e79",
        "brand_secondary": tenant.secondary_color if tenant else "#f2a900",
        "unread_notifications": unread,
        "nav_admin": acting_admin,
        "nav_manager": acting_admin or role in Roles.MANAGERS,
        "nav_scheduler": acting_admin or role in Roles.SCHEDULERS,
        "nav_trainer": role == Roles.TRAINER,
        "nav_student": role == Roles.STUDENT,
        "nav_platform": role == Roles.PLATFORM_ADMIN,
    }
