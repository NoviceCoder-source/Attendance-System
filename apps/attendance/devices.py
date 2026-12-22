import hashlib

from django.conf import settings
from django.utils import timezone

from apps.academics.models import DeviceRegistry

from .models import DeviceStatus


def hash_device_id(tenant_id, raw):
    raw = (raw or "").strip()[:200]
    if not raw:
        return ""
    return hashlib.sha256(f"{settings.SECRET_KEY}:{tenant_id}:{raw}".encode()).hexdigest()


def evaluate_device(student, raw_device_id, user_agent=""):
    """Classify the device used for a check-in and auto-register the first one.

    Returns (device_status, device_hash, flag_reasons).
    """
    tenant = student.tenant
    policy = tenant.settings
    device_hash = hash_device_id(tenant.id, raw_device_id)
    if not device_hash:
        return DeviceStatus.MISSING, "", ["No device identifier was sent"]

    reasons = []
    others = DeviceRegistry.objects.filter(tenant=tenant, device_hash=device_hash, status=DeviceRegistry.Status.ACTIVE).exclude(student=student)
    shared = others.exists()
    if shared:
        reasons.append("Device is registered to another student")

    mine = list(student.devices.all())
    match = next((d for d in mine if d.device_hash == device_hash), None)
    now = timezone.now()
    if match and match.status == DeviceRegistry.Status.ACTIVE:
        match.last_seen_at = now
        match.save(update_fields=["last_seen_at"])
        return (DeviceStatus.SHARED if shared else DeviceStatus.VERIFIED), device_hash, reasons

    active_count = sum(1 for d in mine if d.status == DeviceRegistry.Status.ACTIVE)
    if match is None:
        auto_ok = policy.auto_register_first_device and active_count < policy.max_devices_per_student and not shared
        DeviceRegistry.objects.create(
            tenant=tenant, student=student, device_hash=device_hash, user_agent=user_agent[:300],
            status=DeviceRegistry.Status.ACTIVE if auto_ok else DeviceRegistry.Status.PENDING, last_seen_at=now,
            label=f"Registered {now:%Y-%m-%d}",
        )
        if auto_ok:
            return DeviceStatus.VERIFIED, device_hash, reasons
    elif match.status == DeviceRegistry.Status.REVOKED:
        reasons.append("Device was revoked by an administrator")
        return DeviceStatus.NEW_DEVICE, device_hash, reasons

    if active_count:
        reasons.append("Check-in from a new, unapproved device")
    else:
        reasons.append("Device awaiting approval")
    return (DeviceStatus.SHARED if shared else DeviceStatus.NEW_DEVICE), device_hash, reasons
