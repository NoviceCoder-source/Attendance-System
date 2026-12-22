from django.conf import settings
from django.contrib import admin
from django.urls import include, path, re_path
from django.views.static import serve

from apps.common import views as common_views

urlpatterns = [
    path("", common_views.home, name="home"),
    path("healthz/", common_views.healthz, name="healthz"),
    path("manifest.webmanifest", common_views.manifest, name="manifest"),
    path("sw.js", common_views.service_worker, name="service_worker"),
    path("django-admin/", admin.site.urls),
    path("api/v1/", include("apps.api.urls")),
    # Each app declares its own full paths (/manage/…, /schedule/…, /attendance/…).
    path("", include("apps.accounts.urls")),
    path("", include("apps.tenants.urls")),
    path("", include("apps.academics.urls")),
    path("", include("apps.scheduling.urls")),
    path("", include("apps.attendance.urls")),
    path("", include("apps.reports.urls")),
    path("", include("apps.notifications.urls")),
    path("", include("apps.audit.urls")),
]

if settings.SERVE_MEDIA:
    urlpatterns += [re_path(r"^media/(?P<path>.*)$", serve, {"document_root": settings.MEDIA_ROOT})]
