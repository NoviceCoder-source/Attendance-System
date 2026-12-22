from django.contrib.auth.views import LogoutView
from django.urls import path

from . import views

app_name = "accounts"

urlpatterns = [
    path("login/", views.LoginView.as_view(), name="login"),
    path("logout/", LogoutView.as_view(), name="logout"),
    path("t/<slug:slug>/", views.tenant_login, name="tenant_login"),
    path("account/password/", views.PasswordChangeView.as_view(), name="password_change"),
    path("manage/staff/", views.StaffListView.as_view(), name="staff_list"),
    path("manage/staff/new/", views.StaffCreateView.as_view(), name="staff_create"),
    path("manage/staff/<int:pk>/edit/", views.StaffUpdateView.as_view(), name="staff_edit"),
]
