from django import template
from django.utils.html import format_html

register = template.Library()

STATUS_CLASSES = {
    "PRESENT": "success", "LATE": "warning", "PARTIAL": "info", "ABSENT": "danger", "EXCUSED": "secondary",
    "SCHEDULED": "primary", "CANCELLED": "secondary", "COMPLETED": "dark",
    "PENDING": "warning", "APPROVED": "success", "REJECTED": "danger",
    "ACTIVE": "success", "INACTIVE": "secondary",
}


@register.filter
def status_badge(value, label=None):
    if not value:
        return format_html('<span class="badge text-bg-light">—</span>')
    css = STATUS_CLASSES.get(str(value), "secondary")
    return format_html('<span class="badge text-bg-{}">{}</span>', css, label or str(value).title())


@register.filter
def pct(value):
    if value is None:
        return "—"
    return f"{value:.1f}%"


@register.filter
def pct_class(value, threshold=75):
    if value is None:
        return "text-muted"
    return "text-success" if value >= threshold else ("text-warning" if value >= threshold - 15 else "text-danger")


@register.filter
def get_item(mapping, key):
    return mapping.get(key) if hasattr(mapping, "get") else None


@register.simple_tag(takes_context=True)
def qs_replace(context, **kwargs):
    """Rebuild the current query string with some keys replaced (for pagination)."""
    params = context["request"].GET.copy()
    for key, value in kwargs.items():
        params[key] = value
    return params.urlencode()
