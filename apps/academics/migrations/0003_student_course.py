import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("academics", "0002_initial")]

    operations = [
        migrations.AddField(
            model_name="student",
            name="course",
            field=models.ForeignKey(null=True, on_delete=django.db.models.deletion.PROTECT,
                                    related_name="students", to="academics.course"),
        ),
    ]
