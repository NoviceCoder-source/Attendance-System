"""Scheduled maintenance job. Safe to run as often as you like (idempotent).

Typical cron: every 5 minutes
    python manage.py reconcile_attendance
"""
from django.core.management.base import BaseCommand
from django.utils import timezone

from apps.attendance import services
from apps.scheduling.services import ensure_horizon


class Command(BaseCommand):
    help = "Finalize overdue sessions, extend the schedule horizon and send reminders."

    def add_arguments(self, parser):
        parser.add_argument("--no-horizon", action="store_true", help="Skip generating future occurrences.")
        parser.add_argument("--no-reminders", action="store_true", help="Skip upcoming-session reminders.")
        parser.add_argument("--low-attendance", action="store_true", help="Also send low-attendance alerts (weekly).")
        parser.add_argument("--limit", type=int, default=1000)

    def handle(self, *args, **options):
        now = timezone.now()
        finalized = services.reconcile_overdue(now=now, limit=options["limit"])
        self.stdout.write(f"Finalized {finalized} session occurrence(s).")
        if not options["no_horizon"]:
            created = ensure_horizon(now=now)
            self.stdout.write(f"Generated {created} new occurrence(s).")
        if not options["no_reminders"]:
            reminded = services.send_session_reminders(now=now)
            self.stdout.write(f"Sent reminders for {reminded} occurrence(s).")
        if options["low_attendance"]:
            alerts = services.send_low_attendance_alerts(now=now)
            self.stdout.write(f"Sent {alerts} low-attendance alert(s).")
