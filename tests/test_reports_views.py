"""Attendance calculations, reports, exports, API and page smoke tests."""
from datetime import timedelta

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.academics.models import Student
from apps.attendance import services as svc
from apps.reports import services as reports
from apps.reports.services import Filters

from . import factories as f

AT_BK = (22.6927, 75.8680)


def ctx(d="dev"):
    return svc.ClientContext(device_id=d)


class CalculationTests(TestCase):
    """Two 60-minute sessions for DA1 (s1 and 'both')."""

    def setUp(self):
        self.w = f.World()
        sess = f.session(self.w.tenant, [self.w.da1], [self.w.bk], mode="HYBRID")
        base = timezone.now() - timedelta(days=1)
        self.o1 = f.occurrence(sess, base, 60)
        self.o2 = f.occurrence(sess, base + timedelta(hours=3), 60, slot_offset=1)
        # o1: s1 present full, both leaves after 30 min (partial)
        svc.physical_check_in(self.w.s1, self.o1, self.w.bk, *AT_BK, 10, ctx("a"), now=self.o1.start_at)
        svc.physical_check_in(self.w.both, self.o1, self.w.bk, *AT_BK, 10, ctx("b"), now=self.o1.start_at)
        svc.check_out(self.w.both, self.o1, ctx("b"), *AT_BK, 10, now=self.o1.start_at + timedelta(minutes=30))
        svc.finalize_occurrence(self.o1.id, now=self.o1.attendance_close_at + timedelta(seconds=1))
        # o2: s1 absent then excused; both present
        svc.remote_check_in(self.w.both, self.o2, ctx("b"), now=self.o2.start_at)
        for m in (14, 28, 42, 56):
            svc.participation_ping(self.w.both, self.o2, ctx("b"), now=self.o2.start_at + timedelta(minutes=m))
        svc.finalize_occurrence(self.o2.id, now=self.o2.attendance_close_at + timedelta(seconds=1))

    def test_minutes_and_session_percentages(self):
        s1 = reports.student_summary(self.w.s1)
        self.assertEqual((s1["present"], s1["absent"]), (1, 1))
        self.assertEqual(s1["minute_percent"], 50.0)
        self.assertEqual(s1["session_percent"], 50.0)
        both = reports.student_summary(self.w.both)
        self.assertEqual(both["partial"], 1)
        self.assertEqual(both["minute_percent"], 75.0)  # (30 + 60) / 120
        self.assertEqual(both["session_percent"], 50.0)  # partial does not count as attended
        self.assertEqual((both["physical"], both["remote"]), (1, 1))

    def test_excused_removed_from_denominator(self):
        svc.override_attendance(self.o2, self.w.s1, "EXCUSED", self.w.admin, "Medical leave")
        s1 = reports.student_summary(self.w.s1)
        self.assertEqual(s1["minute_percent"], 100.0)
        self.assertEqual(s1["session_percent"], 100.0)

    def test_cancelled_sessions_excluded(self):
        sess = f.session(self.w.tenant, [self.w.da1], [self.w.bk])
        occ = f.occurrence(sess, timezone.now() - timedelta(hours=5), slot_offset=3)
        from apps.scheduling.services import cancel_occurrence

        cancel_occurrence(occ)
        svc.reconcile_overdue()
        self.assertEqual(reports.student_summary(self.w.s1)["total"], 2)

    def test_policy_switch(self):
        policy = self.w.tenant.settings
        policy.calculation_policy = "SESSIONS"
        policy.save()
        self.w.tenant._settings_cache = None
        self.assertEqual(reports.student_summary(self.w.both)["percent"], 50.0)

    def test_grouped_reports_and_periods(self):
        rows = reports.grouped(self.w.tenant, ["batch__name"], Filters())
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["total"], 4)
        for period in ["daily", "weekly", "monthly", "quarterly", "yearly", "custom"]:
            start, end = reports.period_range(period)
            self.assertLessEqual(start, end)
        self.assertEqual(len(reports.trend(self.w.tenant, Filters(), "month")), 1)
        stats = reports.batch_report(self.w.tenant, self.w.da1, Filters())
        self.assertEqual(stats["occurrences"]["conducted"], 2)
        self.assertEqual(stats["enrolled"], 2)
        self.assertEqual(len(reports.trainer_stats(self.w.tenant, Filters())), 0)

    def test_one_batch_with_students_of_different_courses(self):
        """DA1 holds s1 (course DA) and "both" (course AI); reports follow the student."""
        rows = {r["student__course__name"]: r["total"] for r in
                reports.grouped(self.w.tenant, ["student__course__name"], Filters(batch_ids=[self.w.da1.pk]))}
        self.assertEqual(rows, {"Course DA": 2, "Course AI": 2})
        only_ai = reports.student_rows(self.w.tenant, filters=Filters(course_ids=[self.w.ai.pk]))
        self.assertEqual([r["student_id"] for r in only_ai], [self.w.both.pk])
        self.client.force_login(self.w.admin)
        page = self.client.get(reverse("academics:batch_detail", args=[self.w.da1.pk]))
        self.assertContains(page, "Course DA")
        self.assertContains(page, "Course AI")
        listed = self.client.get(reverse("academics:student_list"), {"course": self.w.ai.pk}).context["object_list"]
        self.assertEqual({s.pk for s in listed}, {self.w.s3.pk, self.w.both.pk})

    def test_exports(self):
        self.client.force_login(self.w.admin)
        for kind in ["students", "batches", "centers", "courses", "sessions", "trainers"]:
            xlsx = self.client.get(reverse("reports:export", args=[kind]) + "?period=yearly")
            self.assertEqual(xlsx.status_code, 200, kind)
            self.assertIn("spreadsheetml", xlsx["Content-Type"])
            pdf = self.client.get(reverse("reports:export", args=[kind]) + "?period=yearly&format=pdf")
            self.assertEqual(pdf.status_code, 200)
            self.assertTrue(pdf.content.startswith(b"%PDF"))


class SmokeTests(TestCase):
    """Every main page renders for its role."""

    def setUp(self):
        self.w = f.World()
        self.sess = f.session(self.w.tenant, [self.w.da1, self.w.da2], [self.w.bk], mode="HYBRID", trainer=self.w.trainer)
        self.occ = f.occurrence(self.sess, timezone.now() + timedelta(minutes=5))
        self.past = f.occurrence(self.sess, timezone.now() - timedelta(days=2), slot_offset=-2)
        svc.finalize_occurrence(self.past.id)

    def assert_ok(self, urls):
        for url in urls:
            res = self.client.get(url)
            self.assertEqual(res.status_code, 200, f"{url} -> {res.status_code}")

    def test_admin_pages(self):
        self.client.force_login(self.w.admin)
        self.assert_ok([
            reverse("reports:dashboard"), reverse("reports:overview"), reverse("reports:overview") + "?period=custom",
            reverse("reports:students"), reverse("reports:centers"), reverse("reports:batch", args=[self.w.da1.pk]),
            reverse("reports:student", args=[self.w.s1.pk]),
            reverse("academics:student_list"), reverse("academics:student_create"), reverse("academics:student_detail", args=[self.w.s1.pk]),
            reverse("academics:student_import"), reverse("academics:batch_list"), reverse("academics:batch_detail", args=[self.w.da1.pk]),
            reverse("academics:course_list"), reverse("academics:course_create"), reverse("tenants:center_list"),
            reverse("tenants:center_detail", args=[self.w.bk.pk]), reverse("tenants:branding"), reverse("tenants:settings"),
            reverse("scheduling:calendar"), reverse("scheduling:session_list"), reverse("scheduling:session_create"),
            reverse("scheduling:session_detail", args=[self.sess.pk]), reverse("scheduling:session_edit", args=[self.sess.pk]),
            reverse("scheduling:occurrence_detail", args=[self.occ.pk]), reverse("scheduling:holiday_list"),
            reverse("scheduling:category_list"), reverse("attendance:exceptions"), reverse("attendance:corrections"),
            reverse("accounts:staff_list"), reverse("accounts:staff_create"), reverse("audit:log"),
            reverse("notifications:inbox"), reverse("accounts:password_change"),
        ])

    def test_student_import_joined_on_and_notes(self):
        self.client.force_login(self.w.admin)
        code = self.w.bk.code
        rows = ("student_id,full_name,mobile,email,course_code,center_code,batch_codes,joined_on,notes\n"
                f"IMP1,With Date,,,DA,{code},,2026-01-07,Course: Data Analytics\n"
                f"IMP2,No Date,,,ai,{code},,,\n"
                f"IMP3,Bad Date,,,DA,{code},,31-09-2026,\n"
                f"IMP4,Bad Course,,,NOPE,{code},,,\n")
        res = self.client.post(reverse("academics:student_import"),
                               {"file": SimpleUploadedFile("s.csv", rows.encode()), "joined_on": ""})
        self.assertEqual(res.context["results"]["created"], 2)
        self.assertEqual(len(res.context["results"]["errors"]), 2)
        first = Student.objects.get(student_code="IMP1")
        self.assertEqual(first.course, self.w.da)
        self.assertEqual((first.joined_on.isoformat(), first.notes), ("2026-01-07", "Course: Data Analytics"))
        self.assertEqual(Student.objects.get(student_code="IMP2").joined_on, timezone.localdate())

    def test_trainer_and_student_pages(self):
        self.client.force_login(self.w.trainer)
        self.assert_ok([reverse("attendance:trainer_dashboard"), reverse("attendance:trainer_live", args=[self.occ.pk]),
                        reverse("scheduling:calendar")])
        self.client.force_login(self.w.s1.user)
        self.assert_ok([reverse("attendance:student_dashboard"), reverse("attendance:student_history"),
                        reverse("attendance:student_corrections"), reverse("attendance:scan"),
                        reverse("attendance:remote_page", args=[self.occ.pk])])

    def test_public_pages(self):
        self.assert_ok(["/login/", "/healthz/", "/manifest.webmanifest", "/sw.js",
                        reverse("attendance:display", args=[self.w.bk.display_key])])
        feed = self.client.get(reverse("attendance:display_feed", args=[self.w.bk.display_key])).json()
        self.assertEqual(len(feed["items"]), 1)
        self.assertIn("<svg", feed["items"][0]["svg"])
        self.assertNotIn(self.w.s1.full_name, str(feed))  # no student data on public endpoint
        self.assertEqual(self.client.get(reverse("attendance:display", args=["wrong-key"])).status_code, 404)

    def test_session_create_flow_scenario_c(self):
        """Create one common session for several batches through the UI."""
        self.client.force_login(self.w.admin)
        from apps.scheduling.models import SessionCategory, SessionOccurrence

        cat = SessionCategory.objects.get(tenant=self.w.tenant, name="Communication Skills")
        today = timezone.localdate()
        res = self.client.post(reverse("scheduling:session_create"), {
            "s-name": "Communication Skills", "s-category": cat.pk, "s-delivery_mode": "PHYSICAL",
            "s-trainer": self.w.trainer.pk, "s-batches": [self.w.da1.pk, self.w.da2.pk, self.w.ai1.pk],
            "s-centers": [self.w.bk.pk], "s-status": "ACTIVE",
            "r-recurrence": "WEEKLY", "r-start_date": today.isoformat(), "r-end_date": (today + timedelta(days=27)).isoformat(),
            "r-start_time": "23:00", "r-end_time": "23:45", "r-interval": 1, "r-weekday_choices": [str(today.weekday())],
            "r-skip_holidays": "on", "r-is_active": "on",
        })
        self.assertEqual(res.status_code, 302, res.context and (res.context["form"].errors, res.context["sform"].errors))
        occs = SessionOccurrence.objects.filter(session__name="Communication Skills")
        self.assertEqual(occs.count(), 4)
        self.assertEqual(occs.first().eligibilities.count(), 4)  # 5 enrollments, 4 unique students

    def test_physical_checkin_via_http(self):
        from apps.attendance.qr import make_token

        self.client.force_login(self.w.s1.user)
        token = make_token(self.occ.pk, self.w.bk.pk, 20)
        self.assertEqual(self.client.get(reverse("attendance:scan_token", args=[token])).status_code, 200)
        res = self.client.post(reverse("attendance:checkin_physical"), {"latitude": AT_BK[0], "longitude": AT_BK[1],
                                                                         "accuracy": 12, "device_id": "phone"},
                               content_type="application/json")
        self.assertTrue(res.json()["ok"], res.json())
        res = self.client.post(reverse("attendance:checkin_physical"), {"latitude": AT_BK[0], "longitude": AT_BK[1]},
                               content_type="application/json")
        self.assertFalse(res.json()["ok"])  # scan consumed: a second post needs a fresh scan

    def test_expired_qr_page(self):
        self.client.force_login(self.w.s1.user)
        res = self.client.get(reverse("attendance:scan_token", args=["1.1.1.abc"]))
        self.assertEqual(res.status_code, 400)


class ApiTests(TestCase):
    def setUp(self):
        self.w = f.World()
        self.sess = f.session(self.w.tenant, [self.w.da1], [self.w.bk], mode="REMOTE")
        self.occ = f.occurrence(self.sess, timezone.now() + timedelta(minutes=5))

    def test_token_auth_and_remote_check_in(self):
        res = self.client.post("/api/v1/auth/token/", {"username": self.w.s1.user.username, "password": f.PASSWORD})
        token = res.json()["token"]
        auth = {"HTTP_AUTHORIZATION": f"Token {token}"}
        sessions = self.client.get("/api/v1/student/sessions/", **auth).json()
        self.assertEqual(len(sessions), 1)
        res = self.client.post("/api/v1/attendance/remote/check-in/", {"token": sessions[0]["remote_token"], "device_id": "x"},
                               content_type="application/json", **auth)
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(res.json()["attendance"]["mode"], "REMOTE")
        self.assertEqual(self.client.get("/api/v1/me/", **auth).json()["role"], "STUDENT")

    def test_branding_is_public_and_minimal(self):
        data = self.client.get(f"/api/v1/branding/{self.w.tenant.slug}/").json()
        self.assertEqual(set(data), {"name", "primary_color", "secondary_color", "logo", "login_title", "login_message", "website"})

    def test_student_endpoints_require_auth(self):
        self.assertIn(self.client.get("/api/v1/student/sessions/").status_code, (401, 403))


class PaginationTests(TestCase):
    def test_lists_paginate_without_errors(self):
        w = f.World()
        for _ in range(30):
            f.student(w.tenant, w.bk, batches=[w.da1])
        self.client.force_login(w.admin)
        for url in [reverse("academics:student_list"), reverse("academics:student_list") + "?page=2"]:
            res = self.client.get(url)
            self.assertEqual(res.status_code, 200)
            self.assertContains(res, "Page ")
