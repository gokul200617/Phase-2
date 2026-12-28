from django.core.management.base import BaseCommand, CommandError

from timetable.historical import import_workbook


class Command(BaseCommand):
    help = ("Import a historical .xlsx as REFERENCE rows (never used for generation). "
            "Rows must be explicitly mapped to official faculty IDs in Setup.")

    def add_arguments(self, parser):
        parser.add_argument("path")

    def handle(self, path, **opts):
        try:
            res = import_workbook(path)
        except FileNotFoundError:
            raise CommandError(f"File not found: {path}")
        self.stdout.write(self.style.SUCCESS(
            f"Imported {res['created']} new reference rows ({res['flagged']} flagged as uncertain). "
            "They do not affect generation."))
