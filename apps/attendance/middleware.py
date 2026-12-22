from django.conf import settings

from .services import maybe_reconcile

SKIP_PREFIXES = ("/static/", "/media/", "/healthz", "/sw.js", "/manifest.webmanifest")


class OpportunisticReconcileMiddleware:
    """Finalize overdue sessions during normal traffic.

    This keeps attendance correct even when no cron/scheduler is running
    (e.g. a free host that sleeps). It runs at most once per
    ``RECONCILE_INTERVAL_SECONDS`` per worker, after the response is built,
    and processes a small batch so no single request is slowed noticeably.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        if settings.OPPORTUNISTIC_RECONCILE and not request.path.startswith(SKIP_PREFIXES):
            maybe_reconcile(settings.RECONCILE_INTERVAL_SECONDS)
        return response
