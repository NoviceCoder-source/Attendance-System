from django.db import migrations


def copy_course(apps, schema_editor):
    """Give each student the course of a batch: an active enrollment first, then the earliest."""
    Student = apps.get_model("academics", "Student")
    Enrollment = apps.get_model("academics", "BatchEnrollment")
    chosen = {}
    rows = Enrollment.objects.order_by("enrolled_on", "id").values_list("student_id", "batch__course_id", "status")
    for student_id, course_id, status in sorted(rows, key=lambda r: r[2] != "ACTIVE"):
        chosen.setdefault(student_id, course_id)
    for student_id, course_id in chosen.items():
        Student.objects.filter(pk=student_id, course__isnull=True).update(course_id=course_id)


class Migration(migrations.Migration):
    dependencies = [("academics", "0003_student_course")]
    operations = [migrations.RunPython(copy_course, migrations.RunPython.noop)]
