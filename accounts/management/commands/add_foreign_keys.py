from django.core.management.base import BaseCommand, CommandError
from django.db import DatabaseError, connection

from accounts import fk_tools
from accounts.db_checks import non_innodb_tables


class Command(BaseCommand):
    help = ("MySQL/MariaDB only: find the database foreign keys that are missing (old MyISAM tables never had them), "
            "report rows that point at nothing, and with --apply add the links that are safe. Never deletes or edits data.")

    def add_arguments(self, parser):
        parser.add_argument("--apply", action="store_true", help="Really add the safe links (without it, only report).")
        parser.add_argument("--app", help="Only this app, e.g. sales or inventory.")

    def handle(self, *args, **opts):
        if connection.vendor != "mysql":
            raise CommandError("This only applies to MySQL/MariaDB; your database is " + connection.vendor +
                               ", which creates foreign keys when the tables are created.")
        old = non_innodb_tables(connection)
        if old:
            raise CommandError(f"{len(old)} table(s) are not InnoDB yet (MyISAM cannot hold foreign keys). "
                               "Run python manage.py convert_innodb --apply first.")
        rows = fk_tools.plan(connection, only_app=opts.get("app"))
        by = {s: [r for r in rows if r["state"] == s] for s in ("present", "missing", "orphans", "error")}
        self.stdout.write(f"{len(rows)} links checked: {len(by['present'])} already in place, {len(by['missing'])} missing and safe to add, "
                          f"{len(by['orphans'])} blocked by orphan rows, {len(by['error'])} could not be checked.")
        for r in by["orphans"]:
            self.stdout.write(self.style.WARNING(
                f"  ORPHANS {r['table']}.{r['column']} -> {r['parent']}: {r['orphans']} row(s) point at nothing, e.g. ids {r['sample']}"))
        for r in by["error"]:
            self.stdout.write(self.style.ERROR(f"  ERROR {r['table']}.{r['column']}: {r['error']}"))
        if by["missing"]:
            self.stdout.write("Safe to add:")
            for r in by["missing"]:
                self.stdout.write(f"  {r['table']}.{r['column']} -> {r['parent']}")
        if not opts["apply"]:
            if by["missing"]:
                self.stdout.write("\nThis was a dry run. Make a backup, then run again with --apply.")
            if by["orphans"]:
                self.stdout.write("Rows that point at nothing are left as they are: look at the ids shown, restore or remove "
                                  "those rows yourself, then run this again.")
            return
        done = failed = 0
        for r in by["missing"]:
            try:
                fk_tools.add_constraint(connection, r)
                done += 1
                self.stdout.write(self.style.SUCCESS(f"  added {r['table']}.{r['column']}"))
            except DatabaseError as exc:
                failed += 1
                self.stderr.write(f"  FAILED {r['table']}.{r['column']}: {exc}")
        msg = f"\n{done} link(s) added, {failed} failed, {len(by['orphans'])} skipped because of orphan rows."
        self.stdout.write((self.style.WARNING if failed or by["orphans"] else self.style.SUCCESS)(msg))
        if failed:
            self.stdout.write("A failure usually means the two columns have different types; send me the message above.")
