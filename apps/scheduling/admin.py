from django.contrib import admin

from .models import Holiday, Session, SessionCategory, SessionOccurrence, SessionSchedule

admin.site.register(SessionCategory, list_display=("name", "tenant"), list_filter=("tenant",))
admin.site.register(Holiday, list_display=("date", "name", "center", "tenant"), list_filter=("tenant",))
admin.site.register(Session, list_display=("name", "category", "delivery_mode", "trainer", "tenant"), list_filter=("tenant",))
admin.site.register(SessionSchedule, list_display=("session", "recurrence", "start_date", "end_date", "start_time"), list_filter=("tenant",))
admin.site.register(SessionOccurrence, list_display=("session", "start_at", "status", "finalized_at"), list_filter=("tenant", "status"))
