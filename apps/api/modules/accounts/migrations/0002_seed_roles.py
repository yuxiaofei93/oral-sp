from django.db import migrations


def seed_roles(apps, schema_editor):
    role = apps.get_model("accounts", "Role")
    role.objects.using(schema_editor.connection.alias).bulk_create(
        [
            role(code="student", name="学生"),
            role(code="teacher", name="教师"),
            role(code="administrator", name="系统管理员"),
        ]
    )


class Migration(migrations.Migration):
    dependencies = [("accounts", "0001_reset_baseline")]

    operations = [migrations.RunPython(seed_roles, migrations.RunPython.noop)]
