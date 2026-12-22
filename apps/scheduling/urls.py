from django.urls import path

from . import views

app_name = "scheduling"

urlpatterns = [
    path("schedule/calendar/", views.calendar_view, name="calendar"),
    path("schedule/sessions/", views.SessionListView.as_view(), name="session_list"),
    path("schedule/sessions/new/", views.session_create, name="session_create"),
    path("schedule/sessions/<int:pk>/", views.session_detail, name="session_detail"),
    path("schedule/sessions/<int:pk>/edit/", views.session_edit, name="session_edit"),
    path("schedule/sessions/<int:session_pk>/schedules/new/", views.schedule_form, name="schedule_create"),
    path("schedule/sessions/<int:session_pk>/schedules/<int:pk>/", views.schedule_form, name="schedule_edit"),
    path("schedule/occurrences/<int:pk>/", views.occurrence_detail, name="occurrence_detail"),
    path("schedule/categories/", views.CategoryListView.as_view(), name="category_list"),
    path("schedule/categories/new/", views.CategoryCreateView.as_view(), name="category_create"),
    path("schedule/categories/<int:pk>/edit/", views.CategoryUpdateView.as_view(), name="category_edit"),
    path("schedule/holidays/", views.HolidayListView.as_view(), name="holiday_list"),
    path("schedule/holidays/new/", views.HolidayCreateView.as_view(), name="holiday_create"),
    path("schedule/holidays/<int:pk>/edit/", views.HolidayUpdateView.as_view(), name="holiday_edit"),
]
