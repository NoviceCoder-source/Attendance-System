"""Load demo data: an institute with two centers, three courses, batches,
trainers, students, recurring sessions (including one common multi-batch
session), four weeks of simulated attendance history and a session that is
open for check-in right now.

    python manage.py seed_demo                      # creates the demo institute
    python manage.py seed_demo --reset              # deletes and recreates it
    python manage.py seed_demo --password 'S3cret!' # choose the demo password

Everything is ordinary data: nothing about this institute is hardcoded in the app.
"""
import random
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from django.contrib.auth.hashers import make_password
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from apps.academics.models import Batch, BatchEnrollment, Course, Student
from apps.accounts.models import TrainerProfile, User
from apps.attendance.models import AttendanceMode, AttendanceStatus, GpsStatus, SessionAttendance, VerificationMethod
from apps.attendance.services import finalize_occurrence
from apps.common.roles import Roles
from apps.scheduling.models import Session, SessionCategory, SessionOccurrence, SessionSchedule, aware
from apps.scheduling.services import refresh_eligibility, sync_schedule
from apps.tenants.models import Center, Tenant

FIRST = ["Aarav", "Diya", "Ishaan", "Ananya", "Kabir", "Meera", "Rohan", "Saanvi", "Arjun", "Kavya", "Vivaan", "Riya",
         "Aditya", "Neha", "Yash", "Pooja", "Kunal", "Sneha", "Rahul", "Tanvi", "Nikhil", "Isha", "Harsh", "Priya",
         "Manav", "Aditi", "Dev", "Simran", "Varun", "Nidhi", "Om", "Khushi", "Parth", "Shreya", "Rudra", "Muskan"]
LAST = ["Sharma", "Verma", "Jain", "Patel", "Gupta", "Joshi", "Agrawal", "Mehta", "Chouhan", "Rathore", "Tiwari", "Malviya"]


class Command(BaseCommand):
    help = "Create a demo institute with realistic sample data."

    def add_arguments(self, parser):
        parser.add_argument("--slug", default="bignalytics")
        parser.add_argument("--name", default="Bignalytics")
        parser.add_argument("--password", default="Demo@12345", help="Password for every demo account.")
        parser.add_argument("--reset", action="store_true", help="Delete the demo institute first.")
        parser.add_argument("--history-days", type=int, default=28)

    def handle(self, *args, **opt):
        random.seed(42)
        self.hashed = make_password(opt["password"])  # hash once; every demo account shares it
        slug = opt["slug"]
        existing = Tenant.objects.filter(slug=slug).first()
        if existing:
            if not opt["reset"]:
                raise CommandError(f"Institute '{slug}' already exists. Use --reset to recreate it.")
            existing.purge()
        with transaction.atomic():
            self.build(slug, opt["name"], opt["password"], opt["history_days"])
        self.build_second_tenant(opt["password"])
        if not User.objects.filter(username="platform").exists():
            User.objects.create_superuser("platform", password=opt["password"], role=Roles.PLATFORM_ADMIN, email="")
        self.stdout.write(self.style.SUCCESS("Demo data ready."))
        self.stdout.write(f"""
Logins (password for all: {opt['password']})
  Platform super admin : platform
  Institute admin      : {slug}-admin
  Center manager (VN)  : {slug}-vn-manager
  Coordinator          : {slug}-coordinator
  Trainers             : {slug}-trainer1 / -trainer2 / -trainer3
  Students             : student IDs DA101... on /login/?t={slug}  (e.g. DA101)
Classroom QR screens  : see Centers > BK / VN > "Classroom QR display"
""")

    # ------------------------------------------------------------------
    def build(self, slug, name, password, history_days):
        tenant = Tenant.objects.create(
            name=name, slug=slug, subdomain=slug, primary_color="#0b3d91", secondary_color="#f5a623",
            address="Indore, Madhya Pradesh", contact_number="+91 00000 00000", website="https://example.com",
            login_title=f"{name} Attendance", login_message="Students: sign in with your Student ID.",
            report_footer=f"{name} · Attendance report", timezone="Asia/Kolkata",
        )
        policy = tenant.settings
        policy.gps_max_accuracy_m = 200
        policy.save()
        self.tenant = tenant
        bk = Center.objects.create(tenant=tenant, name="Bhawarkua", code="BK", address="Bhawarkua Square, Indore",
                                   latitude=Decimal("22.692600"), longitude=Decimal("75.867900"), geofence_radius_m=150)
        vn = Center.objects.create(tenant=tenant, name="Vijaynagar", code="VN", address="Vijay Nagar, Indore",
                                   latitude=Decimal("22.753300"), longitude=Decimal("75.893700"), geofence_radius_m=150)

        def staff(username, role, first, last, centers=()):
            u = self.user(username=f"{slug}-{username}", tenant=tenant, role=role,
                                         first_name=first, last_name=last)
            u.centers.set(centers)
            if role == Roles.TRAINER:
                TrainerProfile.objects.create(tenant=tenant, user=u, specialization=last)
            return u

        staff("admin", Roles.INSTITUTE_ADMIN, "Institute", "Admin")
        staff("vn-manager", Roles.CENTER_MANAGER, "Vijaynagar", "Manager", [vn])
        staff("coordinator", Roles.COORDINATOR, "Course", "Coordinator")
        t1 = staff("trainer1", Roles.TRAINER, "Anil", "Analytics", [bk])
        t2 = staff("trainer2", Roles.TRAINER, "Bhavna", "Machine Learning", [bk, vn])
        t3 = staff("trainer3", Roles.TRAINER, "Chetan", "Soft Skills", [bk, vn])

        da = Course.objects.create(tenant=tenant, name="Data Analytics", code="DA", duration_weeks=24)
        ai = Course.objects.create(tenant=tenant, name="AI / ML", code="AIML", duration_weeks=32)
        gen = Course.objects.create(tenant=tenant, name="Generative AI", code="GENAI", duration_weeks=12)
        start = timezone.localdate() - timedelta(days=60)

        def batch(center, name, code, trainer, st, et):
            b = Batch.objects.create(tenant=tenant, center=center, name=name, code=code,
                                     start_date=start, default_start_time=st, default_end_time=et)
            b.trainers.set([trainer])
            return b

        da_m1 = batch(bk, "DA Morning 1", "DA-M1", t1, time(10), time(12))
        da_m2 = batch(bk, "DA Morning 2", "DA-M2", t1, time(10), time(12))
        ai_m1 = batch(bk, "AI Morning 1", "AI-M1", t2, time(10), time(12))
        gen_m1 = batch(bk, "GenAI Morning 1", "GEN-M1", t2, time(10), time(12))
        da_e1 = batch(vn, "DA Evening 1", "DA-E1", t1, time(17), time(19))
        ai_b2 = batch(vn, "AI Batch 2", "AI-B2", t2, time(14), time(16))
        batches = [(da_m1, da), (da_m2, da), (ai_m1, ai), (gen_m1, gen), (da_e1, da), (ai_b2, ai)]

        names = iter((f, l) for f in FIRST for l in LAST)
        seq = {"DA": 100, "AI": 100, "GEN": 100}
        for b, course in batches:
            prefix = b.code.split("-")[0]
            for _ in range(6):
                seq[prefix] += 1
                first, last = next(names)
                code = f"{prefix}{seq[prefix]}"
                u = self.user(username=f"{slug}-{code}".lower(), tenant=tenant,
                                             role=Roles.STUDENT, first_name=first, last_name=last)
                s = Student.objects.create(tenant=tenant, user=u, student_code=code, full_name=f"{first} {last}",
                                           mobile=f"90000{random.randint(10000, 99999)}", center=b.center, course=course,
                                           joined_on=start)
                BatchEnrollment.objects.create(tenant=tenant, student=s, batch=b, enrolled_on=start)
        # A few students attend a second batch, giving it a mix of courses.
        for s in Student.objects.filter(tenant=tenant, student_code__in=["DA101", "DA102", "AI101"]):
            BatchEnrollment.objects.create(tenant=tenant, student=s, batch=gen_m1, enrolled_on=start)

        cat = {c.name: c for c in SessionCategory.objects.filter(tenant=tenant)}
        today = timezone.localdate()
        hist_start = today - timedelta(days=history_days)

        def session(name, category, mode, trainer, s_batches, s_centers, rec, st, et, **kw):
            s = Session.objects.create(tenant=tenant, name=name, category=cat[category], delivery_mode=mode, trainer=trainer,
                                       remote_join_url="https://meet.example.com/demo" if mode != "PHYSICAL" else "")
            s.batches.set(s_batches)
            s.centers.set(s_centers)
            sch = SessionSchedule.objects.create(tenant=tenant, session=s, recurrence=rec, start_date=hist_start,
                                                 end_date=today + timedelta(days=90), start_time=st, end_time=et, **kw)
            return s, sch

        plans = [
            # Scenario A
            session("Lab Practice", "Lab / Practical", "PHYSICAL", t1, [da_m1], [bk], "WEEKLY", time(10), time(12), weekdays="0,2,4"),
            # Scenario B
            session("Mock Interview", "Mock Interviews", "PHYSICAL", t3, [ai_b2], [vn], "WEEKLY", time(15), time(16), weekdays="5"),
            # Scenario C: ONE common session for four batches
            session("Communication Skills", "Communication Skills", "HYBRID", t3, [da_m1, da_m2, ai_m1, gen_m1], [bk],
                    "WEEKLY", time(12, 30), time(13, 30), weekdays="1,3"),
            session("Machine Learning Fundamentals", "Technical Training", "HYBRID", t2, [ai_m1, ai_b2], [bk, vn],
                    "WEEKLY", time(10), time(12), weekdays="1,3"),
            session("GenAI Live Class", "Technical Training", "REMOTE", t2, [gen_m1], [], "WEEKLY", time(18), time(19),
                    weekdays="0,2,4"),
            session("SQL & Excel Workshop", "Workshops", "PHYSICAL", t1, [da_e1], [vn], "WEEKLY", time(17), time(19),
                    weekdays="0,1,2,3,4"),
            session("Monthly Assessment", "Assessments / Tests", "PHYSICAL", t1, [da_m1, da_m2, da_e1], [bk, vn],
                    "MONTHLY", time(11), time(13)),
        ]
        now = timezone.now()
        for sess, sch in plans:
            self.history(sch, hist_start, today, now)
            sync_schedule(sch, now=now)

        # A hybrid session open for check-in right now, so the QR and remote flows can be tried immediately.
        live, live_sch = session("Doubt-Clearing (live demo)", "Doubt-Clearing", "HYBRID", t1, [da_m1, ai_m1], [bk, vn],
                                 "ONCE", time(0), time(23, 59))
        start_at = now - timedelta(minutes=10)
        occ = SessionOccurrence(tenant=tenant, session=live, schedule=live_sch, slot_date=today, start_at=start_at,
                                end_at=start_at + timedelta(minutes=90), trainer=t1, delivery_mode=live.delivery_mode)
        occ.compute_windows()
        occ.save()
        refresh_eligibility(occ)

    def user(self, **fields):
        return User.objects.create(password=self.hashed, **fields)

    def history(self, schedule, first, today, now):
        """Create past occurrences with simulated attendance and finalize them."""
        tz = schedule.session.primary_timezone()
        for day in schedule.dates_between(first, today - timedelta(days=1)):
            start_at = aware(day, schedule.start_time, tz)
            end_at = aware(day, schedule.end_time, tz)
            occ = SessionOccurrence(tenant=self.tenant, session=schedule.session, schedule=schedule, slot_date=day,
                                    start_at=start_at, end_at=end_at, trainer=schedule.session.trainer,
                                    delivery_mode=schedule.session.delivery_mode)
            occ.compute_windows()
            occ.save()
            if random.random() < 0.04:
                occ.status = SessionOccurrence.Status.CANCELLED
                occ.cancel_reason = "Trainer unavailable"
                occ.save()
                continue
            refresh_eligibility(occ)
            records = []
            for el in occ.eligibilities.select_related("student"):
                # Each student has a stable "reliability" so reports show variety.
                reliability = 0.55 + (el.student_id % 9) * 0.05
                if random.random() > reliability:
                    continue
                remote = occ.delivery_mode == "REMOTE" or (occ.delivery_mode == "HYBRID" and random.random() < 0.3)
                late = random.random() < 0.15
                check_in = start_at + timedelta(minutes=random.randint(12, 25) if late else -random.randint(0, 15))
                leave_early = random.random() < 0.1
                check_out = end_at - timedelta(minutes=random.randint(25, 40)) if leave_early else end_at
                records.append(SessionAttendance(
                    tenant=self.tenant, occurrence=occ, student=el.student, batch=el.batch,
                    center=None if remote else occ.session.centers.first(), status=AttendanceStatus.PRESENT,
                    mode=AttendanceMode.REMOTE if remote else AttendanceMode.PHYSICAL,
                    verification_method=VerificationMethod.REMOTE_TOKEN if remote else VerificationMethod.QR_GPS,
                    gps_status=GpsStatus.NOT_REQUIRED if remote else GpsStatus.VERIFIED, device_status="VERIFIED",
                    check_in_at=check_in, check_out_at=check_out, last_participation_at=check_out,
                ))
            SessionAttendance.objects.bulk_create(records)
            finalize_occurrence(occ.id, now=now)

    def build_second_tenant(self, password):
        """A second, independent institute to demonstrate tenant isolation."""
        if Tenant.objects.filter(slug="demo-academy").exists():
            return
        t = Tenant.objects.create(name="Demo Academy", slug="demo-academy", primary_color="#2e7d32",
                                  secondary_color="#ffb300", login_title="Demo Academy")
        c = Center.objects.create(tenant=t, name="Main Campus", code="MAIN", latitude=Decimal("19.076000"),
                                  longitude=Decimal("72.877700"))
        self.user(username="demo-academy-admin", tenant=t, role=Roles.INSTITUTE_ADMIN)
        course = Course.objects.create(tenant=t, name="Full Stack", code="FS")
        b = Batch.objects.create(tenant=t, center=c, name="FS Batch 1", code="FS1")
        for i in range(1, 6):
            u = self.user(username=f"demo-academy-fs{i:03d}", tenant=t, role=Roles.STUDENT)
            s = Student.objects.create(tenant=t, user=u, student_code=f"FS{i:03d}", full_name=f"Demo Student {i}",
                                       center=c, course=course)
            BatchEnrollment.objects.create(tenant=t, student=s, batch=b)
