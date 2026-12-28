"""Creating and editing staff from the institute's Manage → Staff screens."""
from django.test import TestCase
from django.urls import reverse

from apps.accounts.models import TrainerProfile, User
from apps.common.roles import Roles

from . import factories as f


class StaffCreateTests(TestCase):
    def setUp(self):
        self.w = f.World("gamma")

    def _post_new_trainer(self, username="trainer-new"):
        return self.client.post(reverse("accounts:staff_create"), {
            "username": username, "first_name": "New", "last_name": "Trainer", "email": "",
            "phone": "", "role": Roles.TRAINER, "centers": [self.w.bk.pk, self.w.vn.pk],
            "is_active": "on", "password": "Strong-pass-987", "specialization": "Python",
        })

    def _check_create_flow(self):
        res = self.client.get(reverse("accounts:staff_create"))
        self.assertEqual(res.status_code, 200)
        res = self._post_new_trainer()
        self.assertEqual(res.status_code, 302, getattr(res, "context", None) and res.context["form"].errors)
        u = User.objects.get(username="trainer-new")
        self.assertEqual(u.tenant, self.w.tenant)
        self.assertEqual(set(u.centers.all()), {self.w.bk, self.w.vn})
        self.assertTrue(u.check_password("Strong-pass-987"))
        self.assertEqual(TrainerProfile.objects.get(user=u).specialization, "Python")

    def test_institute_admin_can_create_staff(self):
        self.client.force_login(self.w.admin)
        self._check_create_flow()

    def test_platform_admin_managing_institute_can_create_staff(self):
        platform = User.objects.create_superuser("platform-x", password=f.PASSWORD, role=Roles.PLATFORM_ADMIN)
        self.client.force_login(platform)
        self.client.post(reverse("tenants:tenant_enter", args=[self.w.tenant.pk]))
        self._check_create_flow()

    def test_staff_list_and_edit_pages_load(self):
        self.client.force_login(self.w.admin)
        self.assertEqual(self.client.get(reverse("accounts:staff_list")).status_code, 200)
        self.assertEqual(self.client.get(reverse("accounts:staff_edit", args=[self.w.trainer.pk])).status_code, 200)
