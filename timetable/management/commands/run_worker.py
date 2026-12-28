import time

from django.conf import settings
from django.core.management.base import BaseCommand

from timetable.jobs import work_once


class Command(BaseCommand):
    help = "Process queued timetable generation runs (durable DB-backed queue)."

    def add_arguments(self, parser):
        parser.add_argument("--once", action="store_true", help="Process all queued runs, then exit")

    def handle(self, *args, once=False, **opts):
        self.stdout.write("Timetable worker started" + (" (--once)" if once else "; Ctrl+C to stop"))
        while True:
            run = work_once()
            if run is not None:
                self.stdout.write(f"run #{run.pk}: {run.status} / {run.outcome} (validation: {run.validation_passed})")
                continue
            if once:
                break
            time.sleep(settings.TIMETABLE_WORKER_POLL_SECONDS)
