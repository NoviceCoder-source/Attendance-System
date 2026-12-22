from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin

from .models import TrainerProfile, User


@admin.register(User)
class UserAdmin(BaseUserAdmin):
    list_display = ("username", "first_name", "last_name", "role", "tenant", "is_active")
    list_filter = ("role", "tenant", "is_active")
    fieldsets = BaseUserAdmin.fieldsets + (("Institute", {"fields": ("tenant", "role", "phone", "centers")}),)
    add_fieldsets = BaseUserAdmin.add_fieldsets + (("Institute", {"fields": ("tenant", "role")}),)


admin.site.register(TrainerProfile)
