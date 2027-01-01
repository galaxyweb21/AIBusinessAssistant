"""Create a compressed database backup and prune old ones.

    python manage.py backup_database                 # -> backups/db-YYYYmmdd-HHMMSS.<ext>.gz
    python manage.py backup_database --keep-days 14  # prune older backups (default 14)
    python manage.py backup_database --output-dir /mnt/backups
    python manage.py backup_database --email me@example.com   # or BACKUP_EMAIL_TO=...
    python manage.py backup_database --flush-outbox           # retry pending emails only
    python manage.py backup_database --decrypt FILE.enc       # decrypt an emailed backup

Email is best effort and never causes a failure: offline or SMTP down means the
message stays pending in <output-dir>/outbox and is sent on a later run.

PostgreSQL uses ``pg_dump`` (must be installed); SQLite uses the online backup API
(safe while the app is running). Credentials are passed through the environment, never
on the command line. Ship the resulting file off the server (S3, another host): a backup
on the same disk is not a backup. Exits non-zero on failure so cron/CI can alert.
"""
import os
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from accounts import backup_mail, backup_service


class Command(BaseCommand):
    help = "Create a gzip-compressed database backup and delete backups older than --keep-days."

    def add_arguments(self, parser):
        parser.add_argument("--output-dir", default=os.getenv("BACKUP_DIR", ""))
        parser.add_argument("--keep-days", type=int, default=None,
                            help="Delete backups older than this many days (0 keeps everything).")
        parser.add_argument("--email", default=os.getenv("BACKUP_EMAIL_TO", ""),
                            help="Comma separated recipients; the backup is emailed when the mail server is reachable.")
        parser.add_argument("--flush-outbox", action="store_true",
                            help="Only retry pending backup emails; do not create a new backup.")
        parser.add_argument("--decrypt", metavar="FILE",
                            help="Decrypt an emailed .enc backup using BACKUP_ENCRYPTION_KEY, then exit.")

    def handle(self, *args, **opts):
        key = os.getenv("BACKUP_ENCRYPTION_KEY", "").strip()
        max_mb = int(os.getenv("BACKUP_EMAIL_MAX_MB", "20"))
        if opts["decrypt"]:
            return self._decrypt(opts["decrypt"], key)
        out_dir = backup_service.backup_dir(opts["output_dir"] or None)
        if opts["flush_outbox"]:
            backup_mail.flush(out_dir, log=self.stdout.write, key=key, max_mb=max_mb)
            return
        if opts["keep_days"] is not None:
            os.environ["BACKUP_KEEP_DAYS"] = str(opts["keep_days"])
        recipients = backup_mail.parse_recipients(opts["email"])
        result = backup_service.run_backup(out_dir, trigger="cli", recipients=recipients, log=self.stdout.write)
        if result.get("busy"):
            self.stdout.write("Another backup is already running; nothing to do.")
            return
        if not result["ok"]:
            raise CommandError(result["error"])
        self.stdout.write(self.style.SUCCESS(f"Backup complete: {result['file']}"))

    def _decrypt(self, path, key):
        if not key:
            raise CommandError("Set BACKUP_ENCRYPTION_KEY to decrypt.")
        src = Path(path)
        if not src.exists():
            raise CommandError(f"File not found: {src}")
        try:
            data = backup_mail.decrypt_bytes(src.read_bytes(), key)
        except Exception as exc:  # noqa: BLE001
            raise CommandError("Decryption failed (wrong key or damaged file).") from exc
        dest = src.with_suffix("") if src.suffix == ".enc" else src.with_name(src.name + ".dec")
        dest.write_bytes(data)
        os.chmod(dest, 0o600)
        self.stdout.write(self.style.SUCCESS(f"Decrypted to {dest}"))
