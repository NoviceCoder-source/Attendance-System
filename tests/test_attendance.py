"""Attendance engine: windows, QR, GPS, devices, physical/remote/hybrid, finalization and audit."""
from datetime import timedelta
from decimal import Decimal
from io import StringIO

from django.core.management import call_command
from django.db import IntegrityError, transaction
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.attendance import services as svc
from apps.attendance.models import AttendanceCorrectionRequest, AttendanceVerification, SessionAttendance
from apps.attendance.qr import InvalidToken, make_token, verify_token
from apps.audit.models import AuditLog
from apps.scheduling.models import SessionOccurrence
from apps.scheduling.services import cancel_occurrence

from . import factories as f

AT_BK = (22.6927, 75.8680)  # inside the BK geofence (~10 m away)
FAR = (22.7533, 75.8937)  # ~7 km away


def ctx(device="device-A"):
    return svc.ClientContext(ip="10.0.0.1", user_agent="test", device_id=device)


class Base(TestCase):
    def setUp(self):
        self.w = f.World()
        self.start = timezone.now().replace(microsecond=0) + timedelta(minutes=10)
        self.sess = f.session(self.w.tenant, [self.w.da1, self.w.da2], [self.w.bk], mode="HYBRID", trainer=self.w.trainer)
        self.occ = f.occurrence(self.sess, self.start, minutes=60)

    def checkin(self, student, at=None, loc=AT_BK, device="device-A", accuracy=20):
        return svc.physical_check_in(student, self.occ, self.w.bk, loc[0], loc[1], accuracy, ctx(device),
                                     now=at or self.start - timedelta(minutes=5))


class WindowTests(Base):
    def test_open_and_close_times(self):
        self.assertEqual(self.occ.attendance_open_at, self.start - timedelta(minutes=30))
        self.assertEqual(self.occ.attendance_close_at, self.occ.end_at + timedelta(minutes=30))
        self.assertFalse(self.occ.can_check_in(self.start - timedelta(minutes=31)))
        self.assertTrue(self.occ.can_check_in(self.start - timedelta(minutes=30)))
        self.assertTrue(self.occ.can_check_in(self.occ.end_at))
        self.assertFalse(self.occ.can_check_in(self.occ.end_at + timedelta(minutes=1)))

    def test_checkin_before_window_rejected_and_logged(self):
        with self.assertRaises(svc.AttendanceError) as cm:
            self.checkin(self.w.s1, at=self.start - timedelta(minutes=45))
        self.assertEqual(cm.exception.code, "not_open")

    def test_no_trainer_action_needed(self):
        # The trainer never logs in; attendance opens purely from the stored window.
        att = self.checkin(self.w.s1)
        self.assertEqual(att.status, "PRESENT")


class QrTests(TestCase):
    def test_token_round_trip_and_expiry(self):
        t0 = 1_000_000.0
        token = make_token(5, 7, 20, now=t0)
        self.assertEqual(verify_token(token, 20, now=t0 + 5), (5, 7))
        self.assertEqual(verify_token(token, 20, now=t0 + 25), (5, 7))  # one grace slot
        with self.assertRaises(InvalidToken):
            verify_token(token, 20, now=t0 + 60)  # screenshot reused a minute later
        with self.assertRaises(InvalidToken):
            verify_token(token, 20, now=t0 - 40)  # from the future

    def test_tampered_token_rejected(self):
        token = make_token(5, 7, 20)
        occ, center, slot, sig = token.split(".")
        with self.assertRaises(InvalidToken):
            verify_token(f"6.{center}.{slot}.{sig}", 20)
        with self.assertRaises(InvalidToken):
            verify_token("garbage", 20)


class PhysicalTests(Base):
    def test_success_records_server_time_and_evidence(self):
        at = self.start - timedelta(minutes=2)
        att = self.checkin(self.w.s1, at=at)
        self.assertEqual(att.check_in_at, at)
        self.assertEqual(att.mode, "PHYSICAL")
        self.assertEqual(att.gps_status, "VERIFIED")
        self.assertEqual(att.device_status, "VERIFIED")
        self.assertEqual(att.batch, self.w.da1)
        v = att.verifications.get()
        self.assertLess(v.distance_m, 100)

    def test_outside_geofence_rejected(self):
        with self.assertRaises(svc.AttendanceError) as cm:
            self.checkin(self.w.s1, loc=FAR)
        self.assertEqual(cm.exception.code, "outside_geofence")
        self.assertFalse(SessionAttendance.objects.exists())

    def test_low_accuracy_rejected(self):
        with self.assertRaises(svc.AttendanceError) as cm:
            self.checkin(self.w.s1, accuracy=900)
        self.assertEqual(cm.exception.code, "low_accuracy")

    def test_missing_location_rejected(self):
        with self.assertRaises(svc.AttendanceError):
            self.checkin(self.w.s1, loc=(None, None))

    def test_wrong_center_rejected(self):
        with self.assertRaises(svc.AttendanceError) as cm:
            svc.physical_check_in(self.w.s1, self.occ, self.w.vn, *FAR, 10, ctx(), now=self.start)
        self.assertEqual(cm.exception.code, "wrong_center")

    def test_not_eligible_rejected(self):
        with self.assertRaises(svc.AttendanceError) as cm:
            self.checkin(self.w.s3)  # AI batch is not mapped
        self.assertEqual(cm.exception.code, "not_eligible")

    def test_duplicate_prevented_by_service_and_database(self):
        self.checkin(self.w.s1)
        with self.assertRaises(svc.AttendanceError) as cm:
            self.checkin(self.w.s1)
        self.assertEqual(cm.exception.code, "duplicate")
        with self.assertRaises(IntegrityError), transaction.atomic():
            SessionAttendance.objects.create(tenant=self.w.tenant, occurrence=self.occ, student=self.w.s1, status="PRESENT")

    def test_late_arrival(self):
        att = self.checkin(self.w.s1, at=self.start + timedelta(minutes=11))
        self.assertEqual(att.status, "LATE")

    def test_suspicious_location_is_flagged_not_blocked(self):
        att = self.checkin(self.w.s1, loc=(float(f.BK[0]), float(f.BK[1])), accuracy=0.5)
        self.assertEqual(att.gps_status, "SUSPICIOUS")
        self.assertTrue(att.is_flagged)

    def test_shared_device_flags_both_records(self):
        a1 = self.checkin(self.w.s1, device="phone-1")
        a2 = self.checkin(self.w.s2, device="phone-1")
        a1.refresh_from_db()
        self.assertTrue(a1.is_flagged)
        self.assertTrue(a2.is_flagged)
        self.assertEqual(a2.device_status, "SHARED")

    def test_new_device_flagged_and_strict_mode_rejects(self):
        from apps.academics.models import DeviceRegistry

        DeviceRegistry.objects.create(tenant=self.w.tenant, student=self.w.s1, device_hash="x" * 64)
        att = self.checkin(self.w.s1, device="another-phone")
        self.assertEqual(att.device_status, "NEW_DEVICE")
        self.assertTrue(att.is_flagged)
        policy = self.w.tenant.settings
        policy.strict_device_binding = True
        policy.save()
        DeviceRegistry.objects.create(tenant=self.w.tenant, student=self.w.s2, device_hash="y" * 64)
        with self.assertRaises(svc.AttendanceError) as cm:
            self.checkin(self.w.s2, device="unknown")
        self.assertEqual(cm.exception.code, "device")
        self.assertFalse(SessionAttendance.objects.filter(student=self.w.s2).exists())

    def test_checkout_early_departure_and_minutes(self):
        self.checkin(self.w.s1, at=self.start - timedelta(minutes=5))
        att = svc.check_out(self.w.s1, self.occ, ctx(), *AT_BK, 15, now=self.start + timedelta(minutes=30))
        self.assertTrue(att.early_departure)
        self.assertEqual(att.attended_minutes, 30)

    def test_classroom_checkout_requires_location(self):
        self.checkin(self.w.s1)
        with self.assertRaises(svc.AttendanceError) as cm:
            svc.check_out(self.w.s1, self.occ, ctx(), now=self.start + timedelta(minutes=30))
        self.assertEqual(cm.exception.code, "no_location")
        att = SessionAttendance.objects.get(student=self.w.s1)
        self.assertIsNone(att.check_out_at)  # still checked in; the attempt is logged as rejected
        self.assertTrue(AttendanceVerification.objects.filter(
            occurrence=self.occ, student=self.w.s1, event="REJECTED", success=False).exists())

    def test_classroom_checkout_rejects_imprecise_location(self):
        self.checkin(self.w.s1)
        with self.assertRaises(svc.AttendanceError) as cm:
            svc.check_out(self.w.s1, self.occ, ctx(), *AT_BK, 500, now=self.start + timedelta(minutes=30))
        self.assertEqual(cm.exception.code, "low_accuracy")
        self.assertIsNone(SessionAttendance.objects.get(student=self.w.s1).check_out_at)

    def test_classroom_checkout_outside_center_is_flagged_not_blocked(self):
        self.checkin(self.w.s1)
        att = svc.check_out(self.w.s1, self.occ, ctx(), *FAR, 10, now=self.start + timedelta(minutes=30))
        self.assertIsNotNone(att.check_out_at)
        self.assertTrue(att.is_flagged)
        self.assertIn("Checked out from outside the center", att.flag_reasons)
        self.assertEqual(att.attended_minutes, 30)

    def test_checkout_view_requires_location(self):
        self.checkin(self.w.s1, at=timezone.now())
        self.client.force_login(self.w.s1.user)
        url = reverse("attendance:physical_checkout", args=[self.occ.pk])
        res = self.client.post(url, data={"device_id": "device-A"}, content_type="application/json")
        self.assertFalse(res.json()["ok"])
        self.assertIn("Location is required", res.json()["message"])
        res = self.client.post(url, data={"device_id": "device-A", "latitude": AT_BK[0], "longitude": AT_BK[1],
                                          "accuracy": 10}, content_type="application/json")
        self.assertTrue(res.json()["ok"], res.json())


class RemoteAndHybridTests(Base):
    def test_remote_without_gps(self):
        att = svc.remote_check_in(self.w.s1, self.occ, ctx(), now=self.start)
        self.assertEqual(att.mode, "REMOTE")
        self.assertEqual(att.gps_status, "NOT_REQUIRED")

    def test_remote_checkout_needs_no_gps(self):
        svc.remote_check_in(self.w.s1, self.occ, ctx(), now=self.start)
        att = svc.check_out(self.w.s1, self.occ, ctx(), now=self.start + timedelta(minutes=10))
        self.assertIsNotNone(att.check_out_at)

    def test_hybrid_physical_and_remote_students_share_one_occurrence(self):
        self.checkin(self.w.s1)
        svc.remote_check_in(self.w.s2, self.occ, ctx("device-B"), now=self.start)
        modes = dict(SessionAttendance.objects.filter(occurrence=self.occ).values_list("student_id", "mode"))
        self.assertEqual(modes, {self.w.s1.id: "PHYSICAL", self.w.s2.id: "REMOTE"})

    def test_remote_rejected_for_physical_only_session(self):
        sess = f.session(self.w.tenant, [self.w.da1], [self.w.bk], mode="PHYSICAL")
        occ = f.occurrence(sess, self.start)
        with self.assertRaises(svc.AttendanceError) as cm:
            svc.remote_check_in(self.w.s1, occ, ctx(), now=self.start)
        self.assertEqual(cm.exception.code, "wrong_mode")

    def test_qr_rejected_for_remote_only_session(self):
        sess = f.session(self.w.tenant, [self.w.da1], [], mode="REMOTE")
        occ = f.occurrence(sess, self.start)
        with self.assertRaises(svc.AttendanceError):
            svc.physical_check_in(self.w.s1, occ, self.w.bk, *AT_BK, 10, ctx(), now=self.start)

    def test_open_tab_is_not_proof_partial_without_confirmations(self):
        svc.remote_check_in(self.w.s1, self.occ, ctx(), now=self.start)
        svc.finalize_occurrence(self.occ.id, now=self.occ.attendance_close_at + timedelta(seconds=1))
        att = SessionAttendance.objects.get(student=self.w.s1)
        self.assertEqual(att.attended_minutes, 15)  # one ping interval only
        self.assertEqual(att.status, "PARTIAL")

    def test_participation_confirmations_count_full_session(self):
        svc.remote_check_in(self.w.s1, self.occ, ctx(), now=self.start)
        for minute in (14, 28, 42, 56):
            svc.participation_ping(self.w.s1, self.occ, ctx(), now=self.start + timedelta(minutes=minute))
        svc.finalize_occurrence(self.occ.id, now=self.occ.attendance_close_at + timedelta(seconds=1))
        att = SessionAttendance.objects.get(student=self.w.s1)
        self.assertEqual(att.attended_minutes, 60)
        self.assertEqual(att.status, "PRESENT")
        self.assertEqual(att.participation_confirmations, 4)

    def test_ping_from_other_device_flagged(self):
        svc.remote_check_in(self.w.s1, self.occ, ctx("dev-1"), now=self.start)
        att = svc.participation_ping(self.w.s1, self.occ, ctx("dev-2"), now=self.start + timedelta(minutes=15))
        self.assertTrue(att.is_flagged)


class FinalizationTests(Base):
    def close(self):
        return self.occ.attendance_close_at + timedelta(seconds=1)

    def test_absentees_created_and_idempotent(self):
        self.checkin(self.w.s1)
        self.assertEqual(svc.finalize_occurrence(self.occ.id, now=self.close()), 2)  # s2 and "both"
        self.assertIsNone(svc.finalize_occurrence(self.occ.id, now=self.close()))
        self.assertEqual(svc.reconcile_overdue(now=self.close()), 0)
        statuses = dict(SessionAttendance.objects.filter(occurrence=self.occ).values_list("student_id", "status"))
        self.assertEqual(statuses[self.w.s1.id], "PRESENT")
        self.assertEqual(statuses[self.w.s2.id], "ABSENT")
        self.assertEqual(len(statuses), 3)
        self.occ.refresh_from_db()
        self.assertEqual(self.occ.status, "COMPLETED")

    def test_partial_when_leaving_early(self):
        self.checkin(self.w.s1)
        svc.check_out(self.w.s1, self.occ, ctx(), *AT_BK, 10, now=self.start + timedelta(minutes=20))
        svc.finalize_occurrence(self.occ.id, now=self.close())
        att = SessionAttendance.objects.get(student=self.w.s1)
        self.assertEqual(att.status, "PARTIAL")
        self.assertEqual(att.attended_minutes, 20)

    def test_not_finalized_before_close(self):
        self.assertEqual(svc.reconcile_overdue(now=self.occ.end_at + timedelta(minutes=10)), 0)

    def test_cancelled_sessions_never_produce_absences(self):
        cancel_occurrence(self.occ, reason="Holiday")
        self.assertEqual(svc.reconcile_overdue(now=self.close()), 0)
        self.assertFalse(SessionAttendance.objects.filter(occurrence=self.occ).exists())

    def test_management_command(self):
        past = f.occurrence(self.sess, timezone.now() - timedelta(hours=3), slot_offset=-1)
        out = StringIO()
        call_command("reconcile_attendance", "--no-horizon", stdout=out)
        past.refresh_from_db()
        self.assertIsNotNone(past.finalized_at)
        self.assertIn("Finalized 1", out.getvalue())
        call_command("reconcile_attendance", "--no-horizon", stdout=out)  # second run is harmless
        self.assertEqual(SessionAttendance.objects.filter(occurrence=past).count(), 3)

    def test_opportunistic_reconciliation_on_request(self):
        past = f.occurrence(self.sess, timezone.now() - timedelta(hours=3), slot_offset=-1)
        from django.core.cache import cache

        cache.delete("attendance:reconcile-lock")
        self.client.get("/login/")
        past.refresh_from_db()
        self.assertIsNotNone(past.finalized_at)


class CorrectionAndAuditTests(Base):
    def test_override_keeps_original_status_and_audits(self):
        svc.finalize_occurrence(self.occ.id, now=self.occ.attendance_close_at + timedelta(seconds=1))
        att = svc.override_attendance(self.occ, self.w.s1, "EXCUSED", self.w.admin, reason="Medical certificate")
        self.assertEqual(att.original_status, "ABSENT")
        self.assertEqual(att.status, "EXCUSED")
        log = AuditLog.objects.get(action="attendance_override")
        self.assertEqual(log.actor, self.w.admin)
        self.assertEqual(log.reason, "Medical certificate")
        with self.assertRaises(PermissionError):
            log.reason = "tampered"
            log.save()
        with self.assertRaises(PermissionError):
            log.delete()

    def test_override_requires_reason(self):
        with self.assertRaises(svc.AttendanceError):
            svc.override_attendance(self.occ, self.w.s1, "PRESENT", self.w.admin, reason="")

    def test_correction_request_flow(self):
        svc.finalize_occurrence(self.occ.id, now=self.occ.attendance_close_at + timedelta(seconds=1))
        req = AttendanceCorrectionRequest.objects.create(
            tenant=self.w.tenant, occurrence=self.occ, student=self.w.s2, requested_by=self.w.s2.user,
            requested_status="PRESENT", reason="GPS failed, trainer saw me")
        svc.review_correction(req, self.w.admin, approve=True, note="Confirmed by trainer")
        att = SessionAttendance.objects.get(occurrence=self.occ, student=self.w.s2)
        self.assertEqual(att.status, "PRESENT")
        self.assertEqual(att.original_status, "ABSENT")
        self.assertTrue(self.w.s2.user.notifications.filter(kind="CORRECTION").exists())
        with self.assertRaises(svc.AttendanceError):
            svc.review_correction(req, self.w.admin, approve=False)

    def test_trainer_rejects_flagged_record(self):
        att = self.checkin(self.w.s1, loc=(float(f.BK[0]), float(f.BK[1])), accuracy=0.5)
        svc.trainer_review(att, self.w.trainer, approve=False, note="Not in class")
        att.refresh_from_db()
        self.assertEqual(att.status, "ABSENT")
        self.assertFalse(att.trainer_verified)
        svc.finalize_occurrence(self.occ.id, now=self.occ.attendance_close_at + timedelta(seconds=1))
        att.refresh_from_db()
        self.assertEqual(att.status, "ABSENT")  # finalization respects the manual decision


@override_settings(CRON_SECRET="s3cret")
class CronEndpointTests(Base):
    def test_requires_secret(self):
        self.assertEqual(self.client.post("/api/v1/cron/reconcile/").status_code, 403)
        self.assertEqual(self.client.post("/api/v1/cron/reconcile/", HTTP_X_CRON_SECRET="nope").status_code, 403)
        res = self.client.post("/api/v1/cron/reconcile/?horizon=0", HTTP_X_CRON_SECRET="s3cret")
        self.assertEqual(res.status_code, 200)
        self.assertIn("finalized", res.json())


class GpsOnlyCheckInTests(Base):
    """Institute setting physical_check_in_method = GPS_ONLY: classroom check-in without a QR code."""

    def setUp(self):
        super().setUp()
        s = self.w.tenant.settings
        s.physical_check_in_method = "GPS_ONLY"
        s.save()

    def gps(self, student, loc=AT_BK, accuracy=20, at=None, occ=None, device="device-A"):
        return svc.gps_check_in(student, occ or self.occ, loc[0] if loc else None, loc[1] if loc else None, accuracy,
                                ctx(device), now=at or self.start - timedelta(minutes=5))

    def test_inside_geofence_checks_in_without_qr(self):
        att = self.gps(self.w.s1)
        self.assertEqual((att.status, att.mode, att.verification_method, att.gps_status), ("PRESENT", "PHYSICAL", "GPS", "VERIFIED"))
        self.assertEqual(att.center, self.w.bk)
        ev = att.verifications.get()
        self.assertFalse(ev.qr_valid)

    def test_outside_geofence_and_missing_or_poor_location_rejected(self):
        for loc, accuracy, code in [(FAR, 20, "outside_geofence"), (None, None, "no_location"), (AT_BK, 500, "low_accuracy")]:
            with self.assertRaises(svc.AttendanceError) as cm:
                self.gps(self.w.s1, loc=loc, accuracy=accuracy)
            self.assertEqual(cm.exception.code, code)
        self.assertFalse(SessionAttendance.objects.exists())

    def test_rejected_when_institute_uses_qr(self):
        s = self.w.tenant.settings
        s.physical_check_in_method = "QR_GPS"
        s.save()
        with self.assertRaises(svc.AttendanceError) as cm:
            self.gps(self.w.s1)
        self.assertEqual(cm.exception.code, "qr_required")

    def test_center_without_coordinates_cannot_use_gps_only(self):
        self.w.bk.latitude = self.w.bk.longitude = None
        self.w.bk.save()
        with self.assertRaises(svc.AttendanceError) as cm:
            self.gps(self.w.s1)
        self.assertEqual(cm.exception.code, "no_geofence")

    def test_nearest_center_chosen_for_multi_center_session(self):
        sess = f.session(self.w.tenant, [self.w.da1, self.w.ai1], [self.w.bk, self.w.vn], mode="PHYSICAL")
        occ = f.occurrence(sess, self.start, minutes=60, slot_offset=1)
        att = self.gps(self.w.s1, loc=(22.7534, 75.8938), occ=occ)  # next to VN
        self.assertEqual(att.center, self.w.vn)

    def test_usual_rules_still_apply(self):
        self.gps(self.w.s1)
        with self.assertRaises(svc.AttendanceError) as cm:
            self.gps(self.w.s1)
        self.assertEqual(cm.exception.code, "duplicate")
        with self.assertRaises(svc.AttendanceError) as cm:
            self.gps(self.w.s1, at=self.start - timedelta(minutes=45))
        with self.assertRaises(svc.AttendanceError) as cm:
            self.gps(self.w.s3)
        self.assertEqual(cm.exception.code, "not_eligible")
        late = self.gps(self.w.s2, at=self.start + timedelta(minutes=20), device="device-B")
        self.assertEqual(late.status, "LATE")

    def test_qr_still_accepted_in_gps_only_mode(self):
        att = self.checkin(self.w.s1)
        self.assertEqual(att.verification_method, "QR_GPS")

    def test_student_page_and_endpoint(self):
        self.client.force_login(self.w.s1.user)
        page = self.client.get("/attendance/my/")
        self.assertContains(page, "check in here")
        self.assertNotContains(page, "In class: scan QR")
        res = self.client.post(f"/attendance/check-in/gps/{self.occ.pk}/",
                               {"latitude": AT_BK[0], "longitude": AT_BK[1], "accuracy": 15, "device_id": "dev-1"},
                               content_type="application/json")
        self.assertEqual(res.status_code, 200, res.content)
        self.assertTrue(res.json()["ok"])
        self.assertEqual(SessionAttendance.objects.get(student=self.w.s1).verification_method, "GPS")

    def test_api_gps_check_in(self):
        self.client.force_login(self.w.s2.user)
        res = self.client.post("/api/v1/attendance/physical/check-in/",
                               {"occurrence_id": self.occ.pk, "latitude": AT_BK[0], "longitude": AT_BK[1], "accuracy": 15},
                               content_type="application/json")
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(res.json()["attendance"]["verification_method"], "GPS")

    def test_admin_can_switch_setting(self):
        self.client.force_login(self.w.admin)
        page = self.client.get("/institute/settings/")
        self.assertContains(page, "GPS location only")
