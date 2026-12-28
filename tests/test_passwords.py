"""Temporary passwords: set by staff, replaced by the student at first sign-in."""
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase
from django.urls import reverse

from apps.academics.models import Student

from . import factories as f

CHANGE = "/account/password/"


class TemporaryPasswordTests(TestCase):
    def setUp(self):
        self.w = f.World()
        self.client.force_login(self.w.admin)

    def _create(self, password="Temp-pass-55"):
        res = self.client.post(reverse("academics:student_create"), {
            "student_code": "NEW1", "full_name": "New Student", "course": self.w.da.pk, "center": self.w.bk.pk,
            "status": "ACTIVE", "joined_on": "2026-01-01", "password": password})
        self.assertEqual(res.status_code, 302)
        return Student.objects.get(student_code="NEW1").user

    def _edit(self, student, password):
        res = self.client.post(reverse("academics:student_edit", args=[student.pk]), {
            "student_code": student.student_code, "full_name": student.full_name, "course": self.w.da.pk,
            "center": student.center_id, "status": "ACTIVE", "joined_on": "2026-01-01", "password": password})
        self.assertEqual(res.status_code, 302)
        student.user.refresh_from_db()

    def test_first_sign_in_requires_new_password(self):
        user = self._create()
        c = Client()
        c.post("/login/", {"username": user.username, "password": "Temp-pass-55"})
        for url in ("/", reverse("attendance:student_dashboard"), reverse("attendance:scan")):
            self.assertRedirects(c.get(url), CHANGE)
        self.assertEqual(c.get("/api/v1/me/").status_code, 403)
        self.assertContains(c.get(CHANGE), "temporary password")
        same = c.post(CHANGE, {"old_password": "Temp-pass-55", "new_password1": "Temp-pass-55", "new_password2": "Temp-pass-55"})
        self.assertEqual(same.status_code, 200)
        done = c.post(CHANGE, {"old_password": "Temp-pass-55", "new_password1": "Mine-only-88", "new_password2": "Mine-only-88"})
        self.assertEqual(done.status_code, 302)
        user.refresh_from_db()
        self.assertFalse(user.must_change_password)
        self.assertFalse(user.check_password("Temp-pass-55"))
        self.assertEqual(c.get(reverse("attendance:student_dashboard")).status_code, 200)

    def test_can_log_out_with_temporary_password(self):
        c = Client()
        c.force_login(self._create())
        self.assertRedirects(c.post("/logout/"), "/login/")

    def test_api_token_needs_own_password(self):
        user = self._create()
        body = {"username": user.username, "password": "Temp-pass-55"}
        self.assertEqual(Client().post("/api/v1/auth/token/", body).status_code, 400)
        user.must_change_password = False
        user.save()
        self.assertEqual(Client().post("/api/v1/auth/token/", body).status_code, 200)

    def test_generated_and_imported_passwords_are_temporary(self):
        self.assertTrue(self._create(password="").must_change_password)
        csv = f"student_id,full_name,course_code,center_code\nCSV1,Csv Student,DA,{self.w.bk.code}\n"
        self.client.post(reverse("academics:student_import"), {"file": SimpleUploadedFile("s.csv", csv.encode())})
        self.assertTrue(Student.objects.get(student_code="CSV1").user.must_change_password)

    def test_editing_student(self):
        self._edit(self.w.s1, "")
        self.assertFalse(self.w.s1.user.must_change_password)
        self.assertTrue(self.w.s1.user.check_password(f.PASSWORD))
        self._edit(self.w.s1, "Reset-pass-66")
        self.assertTrue(self.w.s1.user.must_change_password)

    def test_browser_is_told_not_to_fill_saved_password(self):
        for url in (reverse("academics:student_create"), reverse("academics:student_edit", args=[self.w.s1.pk]),
                    reverse("accounts:staff_create")):
            self.assertContains(self.client.get(url), 'autocomplete="new-password"')
        edit = self.client.get(reverse("academics:student_edit", args=[self.w.s1.pk]))
        self.assertContains(edit, "Leave blank to keep the current password")
