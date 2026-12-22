from django.db.models.signals import post_save
from django.dispatch import receiver

from .models import Tenant, TenantSettings


@receiver(post_save, sender=Tenant)
def bootstrap_tenant(sender, instance, created, **kwargs):
    """Every new institute gets default settings and session categories."""
    if not created:
        return
    from apps.scheduling.models import DEFAULT_CATEGORIES, SessionCategory

    TenantSettings.objects.get_or_create(tenant=instance)
    SessionCategory.objects.bulk_create(
        [SessionCategory(tenant=instance, name=name) for name in DEFAULT_CATEGORIES], ignore_conflicts=True
    )
