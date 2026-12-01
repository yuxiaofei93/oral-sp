from pathlib import Path

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.core.serializers.base import DeserializationError
from django.db import DatabaseError

from ...assets import AssetValidationError
from ..transfer import import_cases


class Command(BaseCommand):
    help = "从病例包导入病例、版本和附件，并关联到目标数据库中的账号。"

    def add_arguments(self, parser):
        parser.add_argument("file", type=Path)
        parser.add_argument("--owner", required=True, help="目标数据库中已有的账号邮箱。")

    def handle(self, *args, **options):
        owner = get_user_model().objects.filter(email=options["owner"], is_active=True).first()
        if owner is None:
            raise CommandError("目标数据库中找不到该启用账号。")
        try:
            count = import_cases(options["file"], owner)
        except (
            AssetValidationError,
            DatabaseError,
            DeserializationError,
            KeyError,
            OSError,
            TypeError,
            ValueError,
        ) as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(self.style.SUCCESS(f"已导入 {count} 个病例。"))
