from django.db import migrations


def seed_case_defaults(apps, schema_editor):
    alias = schema_editor.connection.alias
    sequence = apps.get_model("cases", "CaseCodeSequence")
    sequence.objects.using(alias).create(pk=1)
    prompt = apps.get_model("cases", "PatientPromptTemplate")
    prompt.objects.using(alias).create(pk=1)
    follow_up = apps.get_model("cases", "PatientFollowUpTemplate")
    follow_up.objects.using(alias).create(
        pk=1,
        questions=[
            "医生，我这个是什么病啊？",
            "那接下来要怎么治疗呢？",
            "我还需要做什么化验或者检查吗？",
        ],
    )


class Migration(migrations.Migration):
    dependencies = [("cases", "0001_reset_baseline")]

    operations = [migrations.RunPython(seed_case_defaults, migrations.RunPython.noop)]
