import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("simulation", "0009_patient_follow_up_progress"),
    ]

    operations = [
        migrations.AddField(
            model_name="simulationsession",
            name="interview_status",
            field=models.CharField(
                choices=[
                    ("interviewing", "问诊中"),
                    ("awaiting_end_confirmation", "等待结束确认"),
                    ("ended", "问诊对话已结束"),
                ],
                default="interviewing",
                max_length=32,
            ),
        ),
        migrations.AddField(
            model_name="simulationsession",
            name="interview_ended_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AlterField(
            model_name="message",
            name="kind",
            field=models.CharField(
                choices=[
                    ("chat", "普通消息"),
                    ("physical_exam_consent", "体格检查同意"),
                    ("physical_exam_result", "体格检查结果"),
                    ("patient_follow_up_question", "患者主动询问"),
                    ("patient_follow_up_closing", "患者主动问答收尾"),
                    ("interview_end_confirmation", "患者确认问诊是否结束"),
                    ("interview_end_continue", "患者继续问诊回应"),
                    ("interview_end_closing", "问诊结束回应"),
                ],
                default="chat",
                max_length=32,
            ),
        ),
        migrations.CreateModel(
            name="InterviewEndEvent",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                (
                    "confirmation_question",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="triggered_interview_end_events",
                        to="simulation.message",
                    ),
                ),
                (
                    "confirmation_response",
                    models.OneToOneField(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="confirmed_interview_end_event",
                        to="simulation.message",
                    ),
                ),
                (
                    "session",
                    models.OneToOneField(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="interview_end_event",
                        to="simulation.simulationsession",
                    ),
                ),
            ],
        ),
    ]
