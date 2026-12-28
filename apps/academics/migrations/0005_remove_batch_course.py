from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [("academics", "0004_copy_course_from_batch")]

    operations = [
        migrations.AlterModelOptions(name="batch", options={"ordering": ["name"], "verbose_name_plural": "batches"}),
        migrations.RemoveField(model_name="batch", name="course"),
    ]
