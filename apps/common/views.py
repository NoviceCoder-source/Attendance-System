from django.db import connection
from django.http import HttpResponse, JsonResponse
from django.shortcuts import redirect, render
from django.templatetags.static import static
from django.views.decorators.cache import cache_control, never_cache

from .roles import Roles


def home(request):
    """Send each role to its own interface."""
    user = request.user
    if not user.is_authenticated:
        return redirect("accounts:login")
    if user.role == Roles.PLATFORM_ADMIN:
        return redirect("reports:dashboard" if request.tenant else "tenants:tenant_list")
    if user.role == Roles.STUDENT:
        return redirect("attendance:student_dashboard")
    if user.role == Roles.TRAINER:
        return redirect("attendance:trainer_dashboard")
    return redirect("reports:dashboard")


@never_cache
def healthz(request):
    """Liveness/readiness probe for Render, Docker and uptime monitors."""
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
        db_ok = True
    except Exception:
        db_ok = False
    return JsonResponse({"status": "ok" if db_ok else "degraded", "database": db_ok}, status=200 if db_ok else 503)


@cache_control(max_age=3600)
def manifest(request):
    tenant = getattr(request, "tenant", None)
    name = tenant.name if tenant else "Attendance"
    return JsonResponse({
        "name": f"{name} Attendance",
        "short_name": name[:12],
        "start_url": "/",
        "scope": "/",
        "display": "standalone",
        "background_color": "#ffffff",
        "theme_color": tenant.primary_color if tenant else "#1f4e79",
        "icons": [
            {"src": static("img/icon-192.png"), "sizes": "192x192", "type": "image/png"},
            {"src": static("img/icon-512.png"), "sizes": "512x512", "type": "image/png", "purpose": "any maskable"},
        ],
    }, content_type="application/manifest+json")


@cache_control(max_age=0, no_cache=True)
def service_worker(request):
    response = render(request, "pwa/sw.js", content_type="application/javascript")
    response["Service-Worker-Allowed"] = "/"
    return response


def offline(request):  # pragma: no cover - served from the service worker cache
    return HttpResponse("You are offline.")
