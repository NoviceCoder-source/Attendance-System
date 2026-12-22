from django.urls import path

from . import views

app_name = "attendance"

urlpatterns = [
    # student
    path("attendance/my/", views.student_dashboard, name="student_dashboard"),
    path("attendance/my/history/", views.student_history, name="student_history"),
    path("attendance/my/corrections/", views.student_corrections, name="student_corrections"),
    path("attendance/scan/", views.scan_page, name="scan"),
    path("attendance/q/<str:token>/", views.scan_token, name="scan_token"),
    path("attendance/check-in/physical/", views.checkin_physical, name="checkin_physical"),
    path("attendance/check-in/gps/<int:pk>/", views.checkin_gps, name="checkin_gps"),
    path("attendance/remote/<int:pk>/", views.remote_page, name="remote_page"),
    path("attendance/remote/action/<str:action>/", views.remote_action, name="remote_action"),
    path("attendance/check-out/<int:pk>/", views.physical_checkout, name="physical_checkout"),
    # classroom screen (no login; secret per-center link)
    path("display/<str:key>/", views.display, name="display"),
    path("display/<str:key>/feed/", views.display_feed, name="display_feed"),
    # trainer
    path("attendance/trainer/", views.trainer_dashboard, name="trainer_dashboard"),
    path("attendance/trainer/live/<int:pk>/", views.trainer_live, name="trainer_live"),
    path("attendance/verify/<int:pk>/", views.trainer_verify, name="trainer_verify"),
    path("attendance/discrepancy/", views.report_discrepancy, name="report_discrepancy"),
    # staff
    path("attendance/exceptions/", views.exceptions, name="exceptions"),
    path("attendance/corrections/", views.corrections, name="corrections"),
    path("attendance/corrections/<int:pk>/review/", views.correction_review, name="correction_review"),
    path("attendance/override/<int:occurrence_pk>/<int:student_pk>/", views.override, name="override"),
]
