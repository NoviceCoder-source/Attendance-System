from django.urls import path

from . import views

app_name = "reports"

urlpatterns = [
    path("dashboard/", views.dashboard, name="dashboard"),
    path("reports/", views.overview, name="overview"),
    path("reports/students/", views.students_report, name="students"),
    path("reports/students/<int:pk>/", views.student_report, name="student"),
    path("reports/batches/<int:pk>/", views.batch_report, name="batch"),
    path("reports/centers/", views.center_report, name="centers"),
    path("reports/export/<str:kind>/", views.export, name="export"),
]
