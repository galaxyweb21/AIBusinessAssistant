"""Portable backup that needs no database tools (no pg_dump / mysqldump / psql).

Used when the host cannot run ``pg_dump`` (for example Render's Python runtime). The file is a
standard Django JSON fixture of every table's rows. The table structure is not stored: it is
recreated by ``migrate`` on restore. Works on every database engine, so it can also move data
between engines.
"""
import json
from pathlib import Path

from django.core.management import call_command

# Rebuilt automatically by migrate / post_migrate, so never part of the file.
EXCLUDE = ["contenttypes", "auth.permission", "sessions", "admin.logentry"]


class JsonBackupError(Exception):
    pass


def write_backup(dest):
    with open(dest, "w", encoding="utf-8") as fh:
        call_command("dumpdata", natural_foreign=True, exclude=EXCLUDE, stdout=fh, verbosity=0)


def looks_like_backup(path):
    """True when the file is a Django fixture that contains this application's data."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    if not isinstance(data, list):
        return False
    return all(isinstance(r, dict) and "model" in r and "fields" in r for r in data[:50])


def restore(path):
    try:
        call_command("flush", interactive=False, verbosity=0)
        call_command("loaddata", str(path), verbosity=0)
    except Exception as exc:  # noqa: BLE001 - reported to the operator with the rollback hint
        raise JsonBackupError(str(exc)[:500]) from exc
