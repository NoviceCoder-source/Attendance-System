"""Tenant isolation, multi-center isolation, role permissions and white-label resolution."""
from datetime import timedelta

from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.attendance import services as svc
from apps.common.roles import Roles
from apps.tenants.models import Tenant

from . import factories as f


class TenantIsolationTests(TestCase):
    def setUp(self):
        self.a = f.World("alpha")
        self.b = f.World("beta")
        self.client.force_login(self.a.admin)

    def test_lists_only_show_own_tenant(self):
        res = self.client.get(reverse("academics:student_list"))
        self.assertContains(res, self.a.s1.full_name)
        self.assertNotContains(res, self.b.s1.student_code)
        res = self.client.get(reverse("academics:batch_list"))
        self.assertNotContains(res, self.b.da1.code)

    def test_other_tenant_objects_are_404(self):
        for url in [
            reverse("academics:student_detail", args=[self.b.s1.pk]),
            reverse("academics:student_edit", args=[self.b.s1.pk]),
            reverse("academics:batch_detail", args=[self.b.da1.pk]),
            reverse("tenants:center_detail", args=[self.b.bk.pk]),
            reverse("reports:student", args=[self.b.s1.pk]),
            reverse("reports:batch", args=[self.b.da1.pk]),
        ]:
            self.assertEqual(self.client.get(url).status_code, 404, url)

    def test_forms_cannot_reference_other_tenant_objects(self):
        res = self.client.post(reverse("academics:batch_create"), {
            "center": self.b.bk.pk, "name": "Hack", "code": "HACK", "is_active": "on"})
        self.assertEqual(res.status_code, 200)  # form error, not saved
        self.assertFalse(self.a.tenant.academics_batch_set.filter(code="HACK").exists())

    def test_student_form_rejects_other_tenant_course(self):
        res = self.client.post(reverse("academics:student_create"), {
            "student_code": "HACK", "full_name": "Hack", "course": self.b.da.pk, "center": self.a.bk.pk,
            "status": "ACTIVE", "joined_on": "2026-01-01"})
        self.assertEqual(res.status_code, 200)
        self.assertIn("course", res.context["form"].errors)

    def test_student_cannot_check_in_to_other_tenant_session(self):
        sess = f.session(self.b.tenant, [self.b.da1], [self.b.bk])
        occ = f.occurrence(sess, timezone.now() + timedelta(minutes=5))
        with self.assertRaises(svc.AttendanceError) as cm:
            svc.remote_check_in(self.a.s1, occ, svc.ClientContext(device_id="x"))
        self.assertEqual(cm.exception.code, "not_found")

    def test_reports_aggregate_only_own_tenant(self):
        from apps.reports.services import summarize

        for w in (self.a, self.b):
            sess = f.session(w.tenant, [w.da1], [w.bk])
            occ = f.occurrence(sess, timezone.now() - timedelta(hours=3))
            svc.finalize_occurrence(occ.id)
        self.assertEqual(summarize(self.a.tenant)["total"], 2)  # s1 and "both" in DA1 only


class CenterIsolationTests(TestCase):
    def setUp(self):
        self.w = f.World()
        self.manager = f.user(self.w.tenant, Roles.CENTER_MANAGER)
        self.manager.centers.set([self.w.vn])
        self.client.force_login(self.manager)

    def test_center_manager_sees_only_assigned_center(self):
        res = self.client.get(reverse("academics:student_list"))
        self.assertContains(res, self.w.s3.student_code)
        self.assertNotContains(res, self.w.s1.student_code)
        self.assertEqual(self.client.get(reverse("academics:student_detail", args=[self.w.s1.pk])).status_code, 404)
        self.assertEqual(self.client.get(reverse("tenants:center_detail", args=[self.w.bk.pk])).status_code, 404)

    def test_center_manager_without_centers_sees_nothing(self):
        self.manager.centers.clear()
        res = self.client.get(reverse("academics:student_list"))
        self.assertNotContains(res, self.w.s3.student_code)


class PermissionTests(TestCase):
    def setUp(self):
        self.w = f.World()

    def test_anonymous_redirected_to_login(self):
        res = self.client.get(reverse("reports:dashboard"))
        self.assertEqual(res.status_code, 302)
        self.assertIn("/login/", res["Location"])

    def test_student_blocked_from_staff_pages(self):
        self.client.force_login(self.w.s1.user)
        for name in ["reports:dashboard", "academics:student_list", "scheduling:session_list", "accounts:staff_list",
                     "attendance:trainer_dashboard", "tenants:tenant_list"]:
            self.assertEqual(self.client.get(reverse(name)).status_code, 403, name)
        self.assertEqual(self.client.get(reverse("reports:student", args=[self.w.s2.pk])).status_code, 403)
        self.assertEqual(self.client.get(reverse("reports:student", args=[self.w.s1.pk])).status_code, 200)

    def test_trainer_limited_to_trainer_views(self):
        self.client.force_login(self.w.trainer)
        self.assertEqual(self.client.get(reverse("attendance:trainer_dashboard")).status_code, 200)
        self.assertEqual(self.client.get(reverse("reports:dashboard")).status_code, 403)
        self.assertEqual(self.client.get(reverse("academics:student_list")).status_code, 403)

    def test_trainer_cannot_verify_other_trainers_records(self):
        other = f.user(self.w.tenant, Roles.TRAINER)
        sess = f.session(self.w.tenant, [self.w.da1], [self.w.bk], trainer=other)
        occ = f.occurrence(sess, timezone.now() + timedelta(minutes=5))
        from apps.attendance.models import SessionAttendance

        record = SessionAttendance.objects.create(tenant=self.w.tenant, occurrence=occ, student=self.w.s1, status="PRESENT",
                                                  is_flagged=True)
        self.client.force_login(self.w.trainer)
        res = self.client.post(reverse("attendance:trainer_verify", args=[record.pk]), {"decision": "reject"})
        self.assertEqual(res.status_code, 404)

    def test_coordinator_cannot_manage_staff_or_branding(self):
        coord = f.user(self.w.tenant, Roles.COORDINATOR)
        self.client.force_login(coord)
        self.assertEqual(self.client.get(reverse("accounts:staff_list")).status_code, 403)
        self.assertEqual(self.client.get(reverse("tenants:branding")).status_code, 403)
        self.assertEqual(self.client.get(reverse("scheduling:session_create")).status_code, 200)

    def test_platform_admin_enters_tenant(self):
        from apps.accounts.models import User

        root = User.objects.create_user("root", password=f.PASSWORD, role=Roles.PLATFORM_ADMIN)
        self.client.force_login(root)
        self.assertEqual(self.client.get(reverse("tenants:tenant_list")).status_code, 200)
        self.assertEqual(self.client.get(reverse("academics:student_list")).status_code, 403)
        self.client.post(reverse("tenants:tenant_enter", args=[self.w.tenant.pk]))
        self.assertEqual(self.client.get(reverse("academics:student_list")).status_code, 200)

    def test_institute_admin_cannot_open_platform_console(self):
        self.client.force_login(self.w.admin)
        self.assertEqual(self.client.get(reverse("tenants:tenant_list")).status_code, 403)


class WhiteLabelTests(TestCase):
    def test_new_tenant_gets_settings_and_categories(self):
        t = Tenant.objects.create(name="Acme", slug="acme")
        self.assertEqual(t.settings.open_before_minutes, 30)
        from apps.scheduling.models import SessionCategory

        self.assertEqual(SessionCategory.objects.filter(tenant=t).count(), 8)

    @override_settings(ALLOWED_HOSTS=["testserver", ".example.com"])
    def test_login_page_branding_by_slug_and_subdomain(self):
        Tenant.objects.create(name="Acme Coaching", slug="acme", subdomain="acme", primary_color="#123456",
                              login_title="Welcome to Acme")
        res = self.client.get("/login/?t=acme")
        self.assertContains(res, "Welcome to Acme")
        self.assertContains(res, "#123456")
        res = self.client.get("/login/", HTTP_HOST="acme.example.com")
        self.assertContains(res, "Welcome to Acme")

    def test_student_logs_in_with_short_id_on_branded_page(self):
        w = f.World("gamma")
        res = self.client.post(f"/login/?t=gamma", {"username": w.s1.student_code, "password": f.PASSWORD})
        self.assertEqual(res.status_code, 302)
        res = self.client.get("/")
        self.assertRedirects(res, reverse("attendance:student_dashboard"))

    def test_student_short_id_on_generic_login_page(self):
        w = f.World("gamma")
        res = self.client.post("/login/", {"username": w.s1.student_code, "password": f.PASSWORD})
        self.assertEqual(res.status_code, 302)
        self.assertEqual(int(self.client.session["_auth_user_id"]), w.s1.user_id)

    def test_ambiguous_short_id_on_generic_login_page_is_refused(self):
        a = f.World("gamma")
        b = f.World("omega")
        # same ID, same password, two institutes
        f.student(a.tenant, a.bk, code="DUP1")
        sb = f.student(b.tenant, b.bk, code="DUP1")
        res = self.client.post("/login/", {"username": "DUP1", "password": f.PASSWORD})
        self.assertEqual(res.status_code, 200)
        self.assertNotIn("_auth_user_id", self.client.session)
        # the institute's own page still disambiguates
        res = self.client.post("/login/?t=omega", {"username": "DUP1", "password": f.PASSWORD})
        self.assertEqual(int(self.client.session["_auth_user_id"]), sb.user_id)

    def test_platform_admin_creates_institute_with_admin(self):
        from apps.accounts.models import User

        root = User.objects.create_user("root", password=f.PASSWORD, role=Roles.PLATFORM_ADMIN)
        self.client.force_login(root)
        res = self.client.post(reverse("tenants:tenant_create"), {
            "slug": "delta", "name": "Delta Institute", "primary_color": "#112233", "secondary_color": "#445566",
            "timezone": "Asia/Kolkata", "is_active": "on", "admin_username": "delta-admin", "admin_password": "Strong-pass-987",
        })
        self.assertEqual(res.status_code, 302, getattr(res, "context", {}) and res.context["form"].errors)
        admin = User.objects.get(username="delta-admin")
        self.assertEqual(admin.tenant.slug, "delta")
        self.assertEqual(admin.role, Roles.INSTITUTE_ADMIN)
