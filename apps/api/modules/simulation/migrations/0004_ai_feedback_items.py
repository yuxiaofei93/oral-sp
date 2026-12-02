from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("simulation", "0003_ai_feedback")]

    operations = [
        migrations.RenameField(model_name="aifeedback", old_name="draft", new_name="items"),
        migrations.AlterField(
            model_name="aifeedback",
            name="status",
            field=models.CharField(
                choices=[
                    ("queued", "等待生成"),
                    ("running", "生成中"),
                    ("ready", "已生成"),
                    ("failed", "生成失败"),
                ],
                default="queued",
                max_length=12,
            ),
        ),
    ]
