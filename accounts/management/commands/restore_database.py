"""Restore the database from a backup made by ``backup_database``.

    python manage.py restore_database db-20260101-020000.sqlite3.gz
    python manage.py restore_database --latest
    python manage.py restore_database FILE.enc            # emailed, encrypted (needs BACKUP_ENCRYPTION_KEY)
    python manage.py restore_database FILE --yes          # no confirmation prompt (scripts)

Safety:
  * the backup is validated first (SQLite: integrity_check + Django tables present);
  * a snapshot of the CURRENT database is written to the backup folder as
    ``db-pre-restore-<time>...`` before anything is changed, so a restore can itself be undone;
  * you must type "yes" (or pass --yes);
  * ``migrate`` runs afterwards so an older backup is brought up to the current schema.
Stop the app (or accept a brief pause) while restoring.
"""
import gzip
import os
import shutil
import sqlite3
import subprocess
import tempfile
from pathlib import Path

from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, connections

from accounts import backup_mail, backup_service


def validate_sqlite(path):
    try:
        con = sqlite3.connect(str(path))
        try:
            if con.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise CommandError("The backup failed the SQLite integrity check; it is damaged.")
            tables = {r[0] for r in con.execute("select name from sqlite_master where type='table'")}
        finally:
            con.close()
    except sqlite3.DatabaseError as exc:
        raise CommandError(f"This is not a valid SQLite backup: {exc}") from exc
    if "django_migrations" not in tables:
        raise CommandError("This file is not a backup of this application (no django_migrations table).")


def restore_sqlite(src_path, name):
    """Copy ``src_path`` over the live SQLite database using the online backup API."""
    connections.close_all()
    uri = str(name).startswith("file:")
    src = sqlite3.connect(str(src_path))
    dst = sqlite3.connect(str(name), uri=uri)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()


class Command(BaseCommand):
    help = "Restore the database from a backup file (a safety snapshot of the current data is taken first)."

    def add_arguments(self, parser):
        parser.add_argument("file", nargs="?", help="Backup file (.gz or encrypted .enc), or a name inside the backup folder.")
        parser.add_argument("--latest", action="store_true", help="Use the newest backup in the backup folder.")
        parser.add_argument("--yes", action="store_true", help="Do not ask for confirmation.")
        parser.add_argument("--no-snapshot", action="store_true", help="Skip the pre-restore snapshot (not recommended).")
        parser.add_argument("--backup-dir", default=os.getenv("BACKUP_DIR", ""))

    def handle(self, *args, **opts):
        out_dir = backup_service.backup_dir(opts["backup_dir"] or None)
        source = self._resolve(opts, out_dir)
        cfg = connection.settings_dict
        engine = cfg["ENGINE"]
        is_sqlite = engine.endswith("sqlite3")
        is_mysql = "mysql" in engine or "mariadb" in engine
        if not is_sqlite and not is_mysql and "postgres" not in engine:
            raise CommandError(f"Unsupported database engine for restore: {engine}")

        with tempfile.TemporaryDirectory() as tmp:
            plain = self._unpack(source, Path(tmp))
            is_json = plain.suffix == ".json"
            if is_json:
                from accounts import json_backup
                if not json_backup.looks_like_backup(plain):
                    raise CommandError("This file is not a valid data backup (.json).")
            elif is_sqlite:
                validate_sqlite(plain)
            elif plain.suffix != ".sql":
                raise CommandError("This backup was made from a different database engine (expected a .sql dump).")
            elif is_mysql:
                from accounts import mysql_backup
                if not mysql_backup.looks_like_dump(plain):
                    raise CommandError("This file is not a backup of this application (no django_migrations table).")

            self.stdout.write(f"Restore from: {source.name}")
            self.stdout.write(f"Into database: {cfg.get('NAME')}  ({engine.rsplit('.', 1)[-1]})")
            if not opts["yes"]:
                answer = input("This REPLACES all current data. Type 'yes' to continue: ")
                if answer.strip().lower() != "yes":
                    raise CommandError("Cancelled. Nothing was changed.")

            if not opts["no_snapshot"]:
                try:
                    snap = backup_service.create_backup(out_dir, keep_days=0, label="pre-restore-")
                    self.stdout.write(f"Snapshot of current data: {snap.name}")
                except Exception as exc:  # noqa: BLE001
                    raise CommandError(f"Could not take the safety snapshot ({exc}). Nothing was changed; "
                                       "use --no-snapshot to restore anyway.") from exc

            if is_json:
                from accounts import json_backup
                try:
                    json_backup.restore(plain)
                except json_backup.JsonBackupError as exc:
                    raise CommandError(f"{exc} (a pre-restore snapshot was taken; restore it to roll back)") from exc
            elif is_sqlite:
                restore_sqlite(plain, cfg["NAME"])
            elif is_mysql:
                from accounts import mysql_backup
                try:
                    used = mysql_backup.restore(connection, cfg, plain)
                except mysql_backup.MySQLBackupError as exc:
                    raise CommandError(f"{exc} (a pre-restore snapshot was taken; restore it to roll back)") from exc
                self.stdout.write(f"Restored using: {used}")
            else:
                self._restore_postgres(cfg, plain)

        connections.close_all()
        call_command("migrate", interactive=False, verbosity=0)
        self.stdout.write(self.style.SUCCESS("Restore complete. Restart the application."))

    def _resolve(self, opts, out_dir):
        if opts["latest"]:
            rows = backup_service.list_backups(out_dir)
            rows = [r for r in rows if "pre-restore" not in r["name"]]
            if not rows:
                raise CommandError(f"No backups found in {out_dir}.")
            return out_dir / rows[0]["name"]
        if not opts["file"]:
            raise CommandError("Give a backup file or use --latest.")
        path = Path(opts["file"])
        if not path.exists() and (out_dir / opts["file"]).exists():
            path = out_dir / opts["file"]
        if not path.exists():
            raise CommandError(f"File not found: {opts['file']}")
        return path

    @staticmethod
    def _unpack(source, tmp):
        data = source.read_bytes()
        name = source.name
        if name.endswith(".enc"):
            key = os.getenv("BACKUP_ENCRYPTION_KEY", "").strip()
            if not key:
                raise CommandError("This backup is encrypted: set BACKUP_ENCRYPTION_KEY.")
            try:
                data = backup_mail.decrypt_bytes(data, key)
            except Exception as exc:  # noqa: BLE001
                raise CommandError("Decryption failed (wrong key or damaged file).") from exc
            name = name[:-4]
        if name.endswith(".gz"):
            try:
                data = gzip.decompress(data)
            except OSError as exc:
                raise CommandError("The file is not a valid gzip backup.") from exc
            name = name[:-3]
        out = tmp / (Path(name).name or "restore.dat")
        out.write_bytes(data)
        return out

    @staticmethod
    def _restore_postgres(cfg, sql_file):
        if not shutil.which("psql"):
            raise CommandError("psql not found. Install the PostgreSQL client tools.")
        env = dict(os.environ)
        if cfg.get("PASSWORD"):
            env["PGPASSWORD"] = str(cfg["PASSWORD"])
        base = ["psql", "-v", "ON_ERROR_STOP=1", "--host", str(cfg.get("HOST") or "localhost"),
                "--port", str(cfg.get("PORT") or 5432), "--username", str(cfg.get("USER") or ""), str(cfg["NAME"])]
        for args in (["-c", "DROP SCHEMA public CASCADE; CREATE SCHEMA public;"], ["-f", str(sql_file)]):
            proc = subprocess.run(base + args, env=env, capture_output=True, text=True)
            if proc.returncode != 0:
                raise CommandError("psql failed: " + proc.stderr.strip()[:500] +
                                   " (a pre-restore snapshot was taken; restore it to roll back)")
