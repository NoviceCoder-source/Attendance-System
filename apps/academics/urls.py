from django.urls import path

from . import views

app_name = "academics"

urlpatterns = [
    path("manage/courses/", views.CourseListView.as_view(), name="course_list"),
    path("manage/courses/new/", views.CourseCreateView.as_view(), name="course_create"),
    path("manage/courses/<int:pk>/edit/", views.CourseUpdateView.as_view(), name="course_edit"),
    path("manage/batches/", views.BatchListView.as_view(), name="batch_list"),
    path("manage/batches/new/", views.BatchCreateView.as_view(), name="batch_create"),
    path("manage/batches/<int:pk>/", views.batch_detail, name="batch_detail"),
    path("manage/batches/<int:pk>/edit/", views.BatchUpdateView.as_view(), name="batch_edit"),
    path("manage/students/", views.StudentListView.as_view(), name="student_list"),
    path("manage/students/new/", views.StudentCreateView.as_view(), name="student_create"),
    path("manage/students/import/", views.student_import, name="student_import"),
    path("manage/students/<int:pk>/", views.student_detail, name="student_detail"),
    path("manage/students/<int:pk>/edit/", views.StudentUpdateView.as_view(), name="student_edit"),
]
