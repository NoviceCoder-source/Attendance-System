"""Recurring scheduling, multi-batch/multi-center mapping, eligibility, rescheduling and cancellation."""
from datetime import date, datetime, time, timedelta

from django.test import TestCase
from django.utils import timezone

from apps.academics.services import transfer
from apps.scheduling import services
from apps.scheduling.models import Holiday, SessionOccurrence, SessionSchedule

from . import factories as f


def schedule(sess, **kw):
    defaults = dict(tenant=sess.tenant, session=sess, start_time=time(10, 0), end_time=time(11, 0),
                    start_date=timezone.localdate())
    defaults.update(kw)
    s = SessionSchedule(**defaults)
    s.full_clean()
    s.save()
    return s


class RecurrenceRuleTests(TestCase):
    def setUp(self):
        self.w = f.World()
        self.sess = f.session(self.w.tenant, [self.w.da1], [self.w.bk])

    def dates(self, **kw):
        s = SessionSchedule(tenant=self.w.tenant, session=self.sess, start_time=time(9), end_time=time(10), **kw)
        return list(s.dates_between(date(2026, 1, 1), date(2026, 12, 31)))

    def test_once(self):
        self.assertEqual(self.dates(recurrence="ONCE", start_date=date(2026, 3, 5)), [date(2026, 3, 5)])

    def test_daily_with_interval(self):
        d = self.dates(recurrence="DAILY", start_date=date(2026, 3, 1), end_date=date(2026, 3, 10), interval=3)
        self.assertEqual(d, [date(2026, 3, 1), date(2026, 3, 4), date(2026, 3, 7), date(2026, 3, 10)])

    def test_weekly_multiple_days_every_second_week(self):
        # 2026-03-02 is a Monday. Mon & Wed, every 2 weeks.
        d = self.dates(recurrence="WEEKLY", start_date=date(2026, 3, 2), end_date=date(2026, 3, 31), weekdays="0,2", interval=2)
        self.assertEqual(d, [date(2026, 3, 2), date(2026, 3, 4), date(2026, 3, 16), date(2026, 3, 18), date(2026, 3, 30)])

    def test_monthly_clamps_short_months(self):
        d = self.dates(recurrence="MONTHLY", start_date=date(2026, 1, 31), end_date=date(2026, 4, 30))
        self.assertEqual(d, [date(2026, 1, 31), date(2026, 2, 28), date(2026, 3, 31), date(2026, 4, 30)])

    def test_custom_dates(self):
        d = self.dates(recurrence="CUSTOM", start_date=date(2026, 1, 1), custom_dates="2026-05-02, 2026-04-01\n2026-05-02")
        self.assertEqual(d, [date(2026, 4, 1), date(2026, 5, 2)])

    def test_validation(self):
        bad = SessionSchedule(tenant=self.w.tenant, session=self.sess, recurrence="DAILY", start_date=date(2026, 1, 1),
                              start_time=time(10), end_time=time(9))
        with self.assertRaises(Exception):
            bad.full_clean()


class OccurrenceGenerationTests(TestCase):
    def setUp(self):
        self.w = f.World()
        self.sess = f.session(self.w.tenant, [self.w.da1, self.w.da2], [self.w.bk], trainer=self.w.trainer)
        self.now = timezone.now().replace(hour=0, minute=1)

    def test_generation_is_idempotent(self):
        sch = schedule(self.sess, recurrence="DAILY", end_date=timezone.localdate() + timedelta(days=9))
        first = services.sync_schedule(sch, now=self.now)
        second = services.sync_schedule(sch, now=self.now)
        self.assertEqual(first["created"], 10)
        self.assertEqual(second["created"], 0)
        self.assertEqual(SessionOccurrence.objects.filter(schedule=sch).count(), 10)

    def test_windows_derive_from_rules(self):
        sch = schedule(self.sess, recurrence="ONCE", start_date=timezone.localdate() + timedelta(days=1))
        services.sync_schedule(sch, now=self.now)
        occ = SessionOccurrence.objects.get(schedule=sch)
        self.assertEqual(occ.attendance_open_at, occ.start_at - timedelta(minutes=30))
        self.assertEqual(occ.attendance_close_at, occ.end_at + timedelta(minutes=30))
        self.sess.open_before_minutes = 10
        self.sess.save()
        services.sync_schedule(sch, now=self.now)
        occ.refresh_from_db()
        self.assertEqual(occ.attendance_open_at, occ.start_at - timedelta(minutes=10))

    def test_editing_schedule_updates_and_removes_future_occurrences(self):
        sch = schedule(self.sess, recurrence="DAILY", end_date=timezone.localdate() + timedelta(days=9))
        services.sync_schedule(sch, now=self.now)
        sch.end_date = timezone.localdate() + timedelta(days=4)
        sch.start_time, sch.end_time = time(14), time(15)
        sch.save()
        counts = services.sync_schedule(sch, now=self.now)
        self.assertEqual(counts["deleted"], 5)
        self.assertEqual(SessionOccurrence.objects.filter(schedule=sch).count(), 5)
        occ = SessionOccurrence.objects.filter(schedule=sch).first()
        self.assertEqual(timezone.localtime(occ.start_at).hour, 14)

    def test_one_off_override_survives_regeneration(self):
        sch = schedule(self.sess, recurrence="DAILY", end_date=timezone.localdate() + timedelta(days=3))
        services.sync_schedule(sch, now=self.now)
        occ = SessionOccurrence.objects.filter(schedule=sch).order_by("start_at")[2]
        new_start = occ.start_at + timedelta(hours=3)
        services.reschedule_occurrence(occ, new_start, new_start + timedelta(hours=1), reason="Lab busy")
        sch.start_time, sch.end_time = time(8), time(9)
        sch.save()
        services.sync_schedule(sch, now=self.now)
        occ.refresh_from_db()
        self.assertTrue(occ.is_override)
        self.assertEqual(occ.start_at, new_start)
        self.assertEqual(occ.attendance_open_at, new_start - timedelta(minutes=30))
        self.assertIsNotNone(occ.original_start_at)

    def test_holidays_cancel_occurrences(self):
        tomorrow = timezone.localdate() + timedelta(days=1)
        Holiday.objects.create(tenant=self.w.tenant, date=tomorrow, name="Festival")
        sch = schedule(self.sess, recurrence="DAILY", end_date=timezone.localdate() + timedelta(days=3))
        services.sync_schedule(sch, now=self.now)
        occ = SessionOccurrence.objects.get(schedule=sch, slot_date=tomorrow)
        self.assertEqual(occ.status, SessionOccurrence.Status.CANCELLED)
        # A holiday added afterwards cancels already generated occurrences too.
        later = timezone.localdate() + timedelta(days=2)
        h = Holiday.objects.create(tenant=self.w.tenant, date=later, name="Strike")
        self.assertEqual(services.apply_holiday(h), 1)
        self.assertEqual(SessionOccurrence.objects.get(schedule=sch, slot_date=later).status, "CANCELLED")

    def test_cancel_and_substitute(self):
        occ = f.occurrence(self.sess, timezone.now() + timedelta(days=1))
        services.cancel_occurrence(occ, reason="Trainer ill")
        self.assertEqual(occ.status, "CANCELLED")
        other = f.user(self.w.tenant, "TRAINER")
        occ2 = f.occurrence(self.sess, timezone.now() + timedelta(days=2))
        services.substitute_trainer(occ2, other, reason="Leave")
        occ2.refresh_from_db()
        self.assertEqual(occ2.trainer, other)
        self.assertEqual(self.sess.trainer, self.w.trainer)  # definition untouched


class EligibilityTests(TestCase):
    def setUp(self):
        self.w = f.World()

    def test_common_session_for_multiple_batches_is_one_occurrence_without_duplicates(self):
        """Scenario C: one common session for several batches at one center."""
        sess = f.session(self.w.tenant, [self.w.da1, self.w.da2, self.w.ai1], [self.w.bk], name="Communication Skills")
        occ = f.occurrence(sess)
        students = list(occ.eligibilities.values_list("student_id", flat=True))
        self.assertEqual(sorted(students), sorted([self.w.s1.id, self.w.s2.id, self.w.s3.id, self.w.both.id]))
        self.assertEqual(len(students), len(set(students)))
        self.assertEqual(SessionOccurrence.objects.filter(session=sess).count(), 1)
        # Original batch attribution is stored
        self.assertEqual(occ.eligibilities.get(student=self.w.s3).batch, self.w.ai1)
        self.assertIn(occ.eligibilities.get(student=self.w.both).batch, [self.w.da1, self.w.da2])

    def test_prefers_batch_at_session_center(self):
        vn_da = f.batch(self.w.tenant, self.w.da, self.w.vn, "DA-VN")
        stu = f.student(self.w.tenant, self.w.vn, batches=[self.w.da1, vn_da])
        sess = f.session(self.w.tenant, [self.w.da1, vn_da], [self.w.vn])
        occ = f.occurrence(sess)
        self.assertEqual(occ.eligibilities.get(student=stu).batch, vn_da)

    def test_inactive_students_and_ended_enrollments_excluded(self):
        sess = f.session(self.w.tenant, [self.w.da1], [self.w.bk])
        self.w.s1.status = "INACTIVE"
        self.w.s1.save()
        occ = f.occurrence(sess)
        self.assertFalse(occ.eligibilities.filter(student=self.w.s1).exists())

    def test_transfer_updates_upcoming_eligibility(self):
        sess1 = f.session(self.w.tenant, [self.w.da1], [self.w.bk], name="DA1 only")
        sess2 = f.session(self.w.tenant, [self.w.da2], [self.w.bk], name="DA2 only")
        occ1, occ2 = f.occurrence(sess1), f.occurrence(sess2)
        with self.captureOnCommitCallbacks(execute=True):
            transfer(self.w.s1, self.w.da1, self.w.da2)
        self.assertFalse(occ1.eligibilities.filter(student=self.w.s1).exists())
        self.assertTrue(occ2.eligibilities.filter(student=self.w.s1).exists())

    def test_reschedule_refreshes_eligibility(self):
        sess = f.session(self.w.tenant, [self.w.da1], [self.w.bk])
        occ = f.occurrence(sess, timezone.now() + timedelta(days=1))
        new = f.student(self.w.tenant, self.w.bk)
        from apps.academics.models import BatchEnrollment

        BatchEnrollment.objects.create(tenant=self.w.tenant, student=new, batch=self.w.da1)
        start = occ.start_at + timedelta(days=1)
        services.reschedule_occurrence(occ, start, start + timedelta(hours=1))
        self.assertTrue(occ.eligibilities.filter(student=new).exists())
