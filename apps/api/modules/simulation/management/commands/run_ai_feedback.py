from time import sleep

from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import close_old_connections

from modules.simulation.ai_feedback import process_next_feedback


class Command(BaseCommand):
    help = "Generate queued AI teaching feedback outside the submission request."

    def add_arguments(self, parser):
        parser.add_argument("--once", action="store_true", help="Drain current jobs and exit.")

    def handle(self, *args, **options):
        if not settings.AI_FEEDBACK_ENABLED:
            self.stdout.write("AI feedback is disabled.")
            return
        try:
            while True:
                close_old_connections()
                status = process_next_feedback()
                if status is not None:
                    self.stdout.write(f"AI feedback job: {status}")
                elif options["once"]:
                    return
                else:
                    sleep(3)
        except KeyboardInterrupt:
            return
