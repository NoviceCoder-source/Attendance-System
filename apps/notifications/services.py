"""Notification dispatch.

Channels are pluggable: in-app is always on, email is used when SMTP is
configured. A WhatsApp (or SMS) channel can be added by appending a callable to
``CHANNELS``. Failures are logged and swallowed so that notifications can never
block or roll back attendance processing.
"""
import logging

from django.conf import settings
from django.core.mail import send_mail
from django.db import transaction

from .models import Notification

logger = logging.getLogger(__name__)


def _email_channel(notification):
    if not settings.EMAIL_ENABLED or not notification.recipient.email:
        return
    send_mail(
        subject=notification.title,
        message=notification.message,
        from_email=settings.DEFAULT_FROM_EMAIL,
        recipient_list=[notification.recipient.email],
        fail_silently=True,
    )
    Notification.objects.filter(pk=notification.pk).update(emailed=True)


CHANNELS = [_email_channel]


def notify(user, kind, title, message="", link="", tenant=None, email=False):
    """Create an in-app notification; optionally fan out to other channels."""
    try:
        notification = Notification.objects.create(
            tenant=tenant or user.tenant,
            recipient=user,
            kind=kind,
            title=title[:200],
            message=message,
            link=link,
        )
    except Exception:  # pragma: no cover - never break the caller
        logger.exception("Could not create notification")
        return None
    if email:
        for channel in CHANNELS:
            try:
                channel(notification)
            except Exception:  # pragma: no cover
                logger.exception("Notification channel failed")
    return notification


def notify_after_commit(*args, **kwargs):
    """Queue a notification to be sent only after the current transaction commits."""
    transaction.on_commit(lambda: notify(*args, **kwargs))


def notify_many(users, kind, title, message="", link="", tenant=None):
    """Bulk in-app notification (single INSERT)."""
    rows = [
        Notification(tenant=tenant or u.tenant, recipient=u, kind=kind, title=title[:200], message=message, link=link)
        for u in users
    ]
    try:
        Notification.objects.bulk_create(rows, batch_size=500)
    except Exception:  # pragma: no cover
        logger.exception("Bulk notification failed")
