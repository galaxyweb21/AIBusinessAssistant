from django.core.management.base import BaseCommand

from accounts import jobs


class Command(BaseCommand):
    help = ("Queue due email summaries and run waiting background jobs. Once by default (for cron or Windows Task Scheduler "
            "every minute); with --loop it keeps running as its own worker.")

    def add_arguments(self, parser):
        parser.add_argument("--loop", action="store_true", help="Keep running, checking every minute.")

    def handle(self, *args, **opts):
        import time

        while True:
            ran = jobs.tick()
            self.stdout.write(f"{ran} job(s) run")
            if not opts["loop"]:
                return
            time.sleep(jobs.CHECK_EVERY)
