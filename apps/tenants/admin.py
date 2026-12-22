from django.contrib import admin

from .models import Center, Tenant, TenantSettings


class SettingsInline(admin.StackedInline):
    model = TenantSettings
    can_delete = False


@admin.register(Tenant)
class TenantAdmin(admin.ModelAdmin):
    list_display = ("name", "slug", "subdomain", "custom_domain", "is_active")
    search_fields = ("name", "slug")
    inlines = [SettingsInline]


@admin.register(Center)
class CenterAdmin(admin.ModelAdmin):
    list_display = ("name", "code", "tenant", "latitude", "longitude", "geofence_radius_m", "is_active")
    list_filter = ("tenant",)
