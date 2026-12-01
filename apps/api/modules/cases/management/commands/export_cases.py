from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.db import DatabaseError

from ...assets import AssetValidationError
from ..transfer import export_cases, write_archive


class Command(BaseCommand):
    help = "导出病例及其版本和附件。"

    def add_arguments(self, parser):
        parser.add_argument("file", type=Path)
        parser.add_argument("--code", action="append", default=[], help="病例编号，可重复指定。")

    def handle(self, *args, **options):
        try:
            archive, count = export_cases(options["code"])
            write_archive(options["file"], archive)
        except (AssetValidationError, DatabaseError, OSError, ValueError) as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(self.style.SUCCESS(f"已导出 {count} 个病例。"))
