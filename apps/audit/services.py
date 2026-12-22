from .models import AuditLog


def _ip(request):
    if request is None:
        return None
    forwarded = request.META.get("HTTP_X_FORWARDED_FOR")
    ip = forwarded.split(",")[0].strip() if forwarded else request.META.get("REMOTE_ADDR")
    return ip or None


def log_action(request, action, obj=None, changes=None, reason="", actor=None, tenant=None):
    """Write one immutable audit entry. Usable with or without a request."""
    if actor is None and request is not None and request.user.is_authenticated:
        actor = request.user
    if tenant is None:
        tenant = getattr(obj, "tenant", None) if obj is not None else None
        if tenant is None and request is not None:
            tenant = getattr(request, "tenant", None)
    return AuditLog.objects.create(
        tenant=tenant,
        actor=actor,
        action=action,
        object_type=obj._meta.label if obj is not None else "",
        object_id=str(obj.pk) if obj is not None else "",
        object_repr=str(obj)[:255] if obj is not None else "",
        changes=changes or {},
        reason=reason or "",
        ip_address=_ip(request),
    )
