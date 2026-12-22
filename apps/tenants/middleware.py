import zoneinfo

from django.utils import timezone

from .models import Tenant

SESSION_KEY = "platform_tenant_id"  # tenant a platform admin is currently viewing
COOKIE_KEY = "tenant"  # remembers the last login-page tenant on shared devices


def resolve_tenant_from_host(host):
    host = host.split(":")[0].lower()
    tenant = Tenant.objects.filter(custom_domain=host, is_active=True).first()
    if tenant:
        return tenant
    label = host.split(".")[0]
    if label and host.count(".") >= 2:
        return Tenant.objects.filter(subdomain=label, is_active=True).first()
    return None


class TenantMiddleware:
    """Attach ``request.tenant`` and activate the tenant's timezone.

    Resolution order:
    1. Authenticated non-platform users: always their own tenant (cannot be overridden).
    2. Platform admins: tenant chosen in the platform console (optional).
    3. Anonymous visitors: custom domain / subdomain, then ``?t=<slug>``, then cookie.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        tenant = None
        user = getattr(request, "user", None)
        if user is not None and user.is_authenticated:
            if user.role == "PLATFORM_ADMIN":
                tenant_id = request.session.get(SESSION_KEY)
                if tenant_id:
                    tenant = Tenant.objects.filter(pk=tenant_id).first()
            else:
                tenant = user.tenant if user.tenant and user.tenant.is_active else None
        else:
            tenant = resolve_tenant_from_host(request.get_host())
            slug = request.GET.get("t") or request.COOKIES.get(COOKIE_KEY)
            if tenant is None and slug:
                tenant = Tenant.objects.filter(slug=slug, is_active=True).first()
        request.tenant = tenant

        if tenant is not None:
            try:
                timezone.activate(zoneinfo.ZoneInfo(tenant.timezone))
            except zoneinfo.ZoneInfoNotFoundError:  # pragma: no cover
                timezone.deactivate()
        else:
            timezone.deactivate()

        response = self.get_response(request)
        if request.GET.get("t") and tenant is not None and not (user and user.is_authenticated):
            response.set_cookie(COOKIE_KEY, tenant.slug, max_age=60 * 60 * 24 * 365, samesite="Lax")
        return response
