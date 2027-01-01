from django.core.management.base import BaseCommand, CommandError
from django.db import connection

from accounts.db_checks import non_innodb_tables


def _quote(name):
    return "`" + name.replace("`", "``") + "`"


class Command(BaseCommand):
    help = ("MySQL/MariaDB only: list this project's tables that are not InnoDB and, with --apply, convert them one at a time. "
            "InnoDB can roll back a failed sale or stock change and recovers by itself after a power cut. Back up first.")

    def add_arguments(self, parser):
        parser.add_argument("--apply", action="store_true", help="Really convert (without it, only list what would change).")

    def handle(self, *args, **opts):
        if connection.vendor != "mysql":
            raise CommandError("This only applies to MySQL/MariaDB; your database is " + connection.vendor + ".")
        tables = non_innodb_tables(connection)
        if not tables:
            self.stdout.write(self.style.SUCCESS("Every table is already InnoDB. Nothing to do."))
            return
        self.stdout.write(f"{len(tables)} table(s) are not InnoDB:")
        for name in tables:
            self.stdout.write("  " + name)
        if not opts["apply"]:
            self.stdout.write("\nThis was a dry run. Make a backup, then run again with --apply to convert them.")
            return
        failed = []
        for name in tables:
            try:
                with connection.cursor() as cursor:
                    cursor.execute(f"ALTER TABLE {_quote(name)} ENGINE=InnoDB")
                self.stdout.write(self.style.SUCCESS(f"  converted {name}"))
            except Exception as exc:  # noqa: BLE001 - keep going; one table must not stop the rest
                failed.append(name)
                self.stderr.write(f"  FAILED {name}: {exc}")
        left = non_innodb_tables(connection)
        if failed or left:
            self.stdout.write(self.style.WARNING(
                f"\n{len(tables) - len(failed)} converted, {len(failed)} failed. A table reported as crashed must be repaired first "
                "(REPAIR TABLE <name>;). Run this command again to retry the rest."))
        else:
            self.stdout.write(self.style.SUCCESS("\nAll tables are InnoDB now. Also set default-storage-engine=InnoDB in my.ini so new tables match."))
