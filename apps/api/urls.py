from django.urls import path

from . import views

app_name = "api"

urlpatterns = [
    path("auth/token/", views.TokenView.as_view(), name="token"),
    path("me/", views.me, name="me"),
    path("branding/<slug:slug>/", views.branding, name="branding"),
    path("student/sessions/", views.student_sessions, name="student_sessions"),
    path("student/attendance/", views.student_attendance, name="student_attendance"),
    path("student/summary/", views.student_summary, name="student_summary"),
    path("attendance/remote/<str:action>/", views.remote_action, name="remote_action"),
    path("attendance/physical/check-in/", views.physical_check_in, name="physical_check_in"),
    path("reports/batches/", views.batch_summary, name="batch_summary"),
    path("cron/reconcile/", views.cron_reconcile, name="cron_reconcile"),
]
