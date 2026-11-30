from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("cases", "0013_patient_follow_up_configuration")]

    operations = [
        migrations.AddField(
            model_name="caseversion",
            name="patient_notes",
            field=models.TextField(blank=True, null=True),
        ),
    ]
