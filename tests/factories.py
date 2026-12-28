"""Small builders for tests (no external factory library)."""
import itertools
from datetime import timedelta
from decimal import Decimal

from django.utils import timezone

from apps.academics.models import Batch, Course, Student
from apps.academics.services import enroll
from apps.accounts.models import User
from apps.common.roles import Roles
from apps.scheduling.models import Session, SessionCategory, SessionOccurrence
from apps.scheduling.services import refresh_eligibility
from apps.tenants.models import Center, Tenant

PASSWORD = "Test-pass-123"
_seq = itertools.count(1)

BK = (Decimal("22.692600"), Decimal("75.867900"))


def tenant(slug=None, **kw):
    slug = slug or f"inst{next(_seq)}"
    return Tenant.objects.create(name=kw.pop("name", slug.title()), slug=slug, **kw)


def center(t, code="BK", lat=BK[0], lng=BK[1], radius=100):
    return Center.objects.create(tenant=t, name=f"Center {code}", code=code, latitude=lat, longitude=lng,
                                 geofence_radius_m=radius)


def user(t, role, username=None, **kw):
    username = username or f"{role.lower()}{next(_seq)}"
    return User.objects.create_user(username=username, password=PASSWORD, tenant=t, role=role, **kw)


def course(t, code="DA"):
    return Course.objects.create(tenant=t, name=f"Course {code}", code=code)


def batch(t, ctr, code):
    return Batch.objects.create(tenant=t, center=ctr, name=f"Batch {code}", code=code)


def student(t, ctr, code=None, batches=(), crs=None):
    code = code or f"S{next(_seq):04d}"
    u = User.objects.create_user(username=f"{t.slug}-{code}".lower(), password=PASSWORD, tenant=t, role=Roles.STUDENT)
    s = Student.objects.create(tenant=t, user=u, student_code=code, full_name=f"Student {code}", center=ctr, course=crs)
    for b in batches:
        enroll(s, b)
    return s


def session(t, batches, centers, mode="PHYSICAL", trainer=None, name="Session"):
    cat = SessionCategory.objects.filter(tenant=t).first()
    s = Session.objects.create(tenant=t, name=name, category=cat, delivery_mode=mode, trainer=trainer)
    s.batches.set(batches)
    s.centers.set(centers)
    return s


def occurrence(sess, start_at=None, minutes=60, slot_offset=0):
    start_at = start_at or (timezone.now() + timedelta(minutes=5))
    occ = SessionOccurrence(tenant=sess.tenant, session=sess, slot_date=start_at.date() + timedelta(days=slot_offset),
                            start_at=start_at, end_at=start_at + timedelta(minutes=minutes), trainer=sess.trainer,
                            delivery_mode=sess.delivery_mode)
    occ.compute_windows()
    occ.save()
    refresh_eligibility(occ)
    return occ


class World:
    """A ready-made institute: two centers, three courses, batches, students, a trainer."""

    def __init__(self, slug=None):
        self.tenant = tenant(slug)
        self.bk = center(self.tenant, "BK")
        self.vn = center(self.tenant, "VN", lat=Decimal("22.753300"), lng=Decimal("75.893700"))
        self.da = course(self.tenant, "DA")
        self.ai = course(self.tenant, "AI")
        self.da1 = batch(self.tenant, self.bk, f"DA1-{self.tenant.slug}")
        self.da2 = batch(self.tenant, self.bk, f"DA2-{self.tenant.slug}")
        self.ai1 = batch(self.tenant, self.vn, f"AI1-{self.tenant.slug}")
        self.admin = user(self.tenant, Roles.INSTITUTE_ADMIN)
        self.trainer = user(self.tenant, Roles.TRAINER)
        self.s1 = student(self.tenant, self.bk, batches=[self.da1], crs=self.da)
        self.s2 = student(self.tenant, self.bk, batches=[self.da2], crs=self.da)
        self.s3 = student(self.tenant, self.vn, batches=[self.ai1], crs=self.ai)
        self.both = student(self.tenant, self.bk, batches=[self.da1, self.da2], crs=self.ai)  # two batches, other course
