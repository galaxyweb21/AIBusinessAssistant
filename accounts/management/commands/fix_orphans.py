import datetime
from pathlib import Path

from django.conf import settings
from django.core.management import call_command
from django.core.management.base import BaseCommand
from django.db import connection, transaction

from accounts import fk_tools


class Command(BaseCommand):
    help = ("Rows that point at something that no longer exists (they block add_foreign_keys). Shows each one and, with "
            "--apply, saves it to a backup file first and then sets the link empty (when the column allows it) or "
            "removes the row. Nothing is changed without --apply.")

    def add_arguments(self, parser):
        parser.add_argument("--apply", action="store_true", help="Really fix them (without it, only show).")
        parser.add_argument("--app", help="Only this app, e.g. inventory.")
        parser.add_argument("--backup-dir", help="Where the backup file goes (default: the backups folder).")
        parser.add_argument("--then-add-keys", action="store_true", help="After fixing, run add_foreign_keys --apply.")

    def handle(self, *args, **opts):
        plan = fk_tools.plan(connection, only_app=opts.get("app"), existing=fk_tools.existing_fk_columns)
        orphans = [r for r in plan if r["state"] == "orphans"]
        if not orphans:
            self.stdout.write(self.style.SUCCESS("No rows point at nothing. Nothing to fix."))
            return
        work = []
        for r in orphans:
            from django.apps import apps
            model = apps.get_model(r["model"])
            field = model._meta.get_field(r["field"])
            pks = fk_tools.orphan_ids(connection, model, field)
            action = "set the link empty" if field.null else "remove the row"
            self.stdout.write(self.style.WARNING(f"\n{r['table']}.{r['column']} -> {r['parent']}: {len(pks)} row(s) point at nothing. "
                                                 f"Fix: {action}."))
            for pk in pks[:10]:
                self.stdout.write(f"   id {pk}: {fk_tools.describe(model, pk)}")
            if not field.null:
                extra = fk_tools.cascade(model, pks)
                if extra:
                    self.stdout.write("   removing them also removes: " + ", ".join(f"{n} {m}" for m, n in extra.items()))
            work.append((model, field, pks))
        if not opts["apply"]:
            self.stdout.write("\nThis was a dry run. Look at the rows above (your own test data? then it is safe), make a "
                              "database backup, then run again with --apply. A copy of every row is also saved to a file first.")
            return
        folder = Path(opts.get("backup_dir") or Path(settings.BASE_DIR) / "backups")
        folder.mkdir(parents=True, exist_ok=True)
        stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
        with transaction.atomic():
            for model, field, pks in work:
                path = folder / f"orphans-{model._meta.db_table}-{field.column}-{stamp}.json"
                saved = fk_tools.backup_rows(model, pks, path)
                if field.null:
                    model._default_manager.filter(pk__in=pks).update(**{field.name: None})
                    self.stdout.write(self.style.SUCCESS(f"  {model._meta.label}.{field.name}: emptied on {len(pks)} row(s); copy in {path}"))
                else:
                    model._default_manager.filter(pk__in=pks).delete()
                    self.stdout.write(self.style.SUCCESS(f"  {model._meta.label}: removed {len(pks)} row(s) ({saved} saved incl. dependants) to {path}"))
        self.stdout.write("\nTo put a row back later: python manage.py loaddata <that file>.")
        if opts["then_add_keys"]:
            self.stdout.write("\nAdding the database links now...")
            call_command("add_foreign_keys", apply=True, stdout=self.stdout)
        else:
            self.stdout.write("Now run: python manage.py add_foreign_keys --apply")
