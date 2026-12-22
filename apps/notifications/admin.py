from django.contrib import admin

from .models import Notification

admin.site.register(Notification, list_display=("recipient", "kind", "title", "is_read", "created_at"), list_filter=("tenant", "kind"))
