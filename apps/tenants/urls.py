from django.urls import path

from . import views

app_name = "tenants"

urlpatterns = [
    path("platform/", views.tenant_list, name="tenant_list"),
    path("platform/new/", views.tenant_create, name="tenant_create"),
    path("platform/<int:pk>/edit/", views.tenant_edit, name="tenant_edit"),
    path("platform/<int:pk>/enter/", views.tenant_enter, name="tenant_enter"),
    path("platform/exit/", views.tenant_exit, name="tenant_exit"),
    path("institute/branding/", views.branding, name="branding"),
    path("institute/settings/", views.attendance_settings, name="settings"),
    path("manage/centers/", views.CenterListView.as_view(), name="center_list"),
    path("manage/centers/new/", views.CenterCreateView.as_view(), name="center_create"),
    path("manage/centers/<int:pk>/", views.center_detail, name="center_detail"),
    path("manage/centers/<int:pk>/edit/", views.CenterUpdateView.as_view(), name="center_edit"),
    path("manage/centers/<int:pk>/rotate-key/", views.center_rotate_key, name="center_rotate_key"),
]
