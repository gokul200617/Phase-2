from django.core.management.base import BaseCommand, CommandError

from timetable.demo import DEMO_PASSWORD, DEMO_SEMESTER, build_demo


class Command(BaseCommand):
    help = "Create SYNTHETIC demo data (refuses to run if the demo semester already exists)."

    def handle(self, *args, **opts):
        try:
            build_demo()
        except RuntimeError as exc:
            raise CommandError(str(exc))
        self.stdout.write(self.style.SUCCESS(f"Created synthetic demo semester {DEMO_SEMESTER}."))
        self.stdout.write(f"Admin login: demo_admin / {DEMO_PASSWORD}")
        self.stdout.write(f"Teacher logins: demo_t01 ... demo_t12 / {DEMO_PASSWORD}  (demo_t01 has not submitted yet)")
