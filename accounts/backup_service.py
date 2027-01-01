"""Database backup engine shared by the management command, the scheduler and the admin page.

Layout of a backup directory (BACKUP_DIR, default ``<project>/backups``)::

    db-YYYYmmdd-HHMMSS.<sqlite3|sql|json>.gz   the backups (mode 600)
    outbox/                               emails waiting for a connection (see backup_mail)
    status.json                           last attempt / last success / last error
    scheduler.lock                        short-lived lock so only one process backs up at a time
"""
import gzip
import json
import os
import shutil
import sqlite3
import subprocess
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

from django.conf import settings
from django.db import connection
from django.utils import timezone

from accounts import backup_mail

PREFIX = "db-"
STATUS_FILE = "status.json"
LOCK_FILE = "scheduler.lock"
LOCK_STALE_SECONDS = 15 * 60


class BackupError(Exception):
    pass


def backup_dir(path=None):
    d = Path(path or os.getenv("BACKUP_DIR") or (Path(settings.BASE_DIR) / "backups"))
    d.mkdir(parents=True, exist_ok=True)
    return d


# ---- status ------------------------------------------------------------------
def read_status(out_dir):
    try:
        return json.loads((Path(out_dir) / STATUS_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def write_status(out_dir, **changes):
    status = read_status(out_dir)
    status.update(changes)
    tmp = Path(out_dir) / (STATUS_FILE + ".tmp")
    tmp.write_text(json.dumps(status), encoding="utf-8")
    os.replace(tmp, Path(out_dir) / STATUS_FILE)
    return status


# ---- locking -----------------------------------------------------------------
@contextmanager
def backup_lock(out_dir):
    """Yield True when this process got the lock, False if another run is active."""
    lock = Path(out_dir) / LOCK_FILE
    got = False
    try:
        try:
            fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            try:
                if time.time() - lock.stat().st_mtime > LOCK_STALE_SECONDS:
                    lock.unlink(missing_ok=True)  # crashed run
                    fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                else:
                    fd = None
            except OSError:
                fd = None
        if fd is not None:
            os.write(fd, str(os.getpid()).encode())
            os.close(fd)
            got = True
        yield got
    finally:
        if got:
            lock.unlink(missing_ok=True)


# ---- creating backups --------------------------------------------------------
def _sqlite(cfg, dest):
    connection.ensure_connection()
    dst = sqlite3.connect(str(dest))
    try:
        connection.connection.backup(dst)
    finally:
        dst.close()


def _postgres(cfg, dest):
    if not shutil.which("pg_dump"):
        raise BackupError("pg_dump not found. Install the PostgreSQL client tools.")
    env = dict(os.environ)
    if cfg.get("PASSWORD"):
        env["PGPASSWORD"] = str(cfg["PASSWORD"])
    cmd = ["pg_dump", "--no-owner", "--no-privileges", "--format=plain",
           "--host", str(cfg.get("HOST") or "localhost"), "--port", str(cfg.get("PORT") or 5432),
           "--username", str(cfg.get("USER") or ""), "--file", str(dest), str(cfg["NAME"])]
    proc = subprocess.run(cmd, env=env, capture_output=True, text=True)
    if proc.returncode != 0:
        raise BackupError(f"pg_dump failed: {proc.stderr.strip()[:500]}")


def _mysql(cfg, dest):
    from accounts import mysql_backup
    connection.ensure_connection()
    try:
        mysql_backup.write_backup(connection, cfg, dest)
    except mysql_backup.MySQLBackupError as exc:
        raise BackupError(str(exc)) from exc


def _json(cfg, dest):
    from accounts import json_backup
    connection.ensure_connection()
    try:
        json_backup.write_backup(dest)
    except Exception as exc:  # noqa: BLE001
        raise BackupError(f"Data export failed: {str(exc)[:500]}") from exc


def _use_json(engine):
    """True when the tool-free JSON format should be used for this (non-sqlite) engine."""
    if os.getenv("BACKUP_FORMAT", "").strip().lower() == "json":
        return True
    return "postgres" in engine and not shutil.which("pg_dump")


def create_backup(out_dir, keep_days=14, label=""):
    """Write one gzip backup, prune old ones, return its path. Raises BackupError."""
    out_dir = Path(out_dir)
    cfg = connection.settings_dict
    engine = cfg["ENGINE"]
    if _use_json(engine) and not engine.endswith("sqlite3"):
        ext, writer = "json", _json
    elif engine.endswith("sqlite3"):
        ext, writer = "sqlite3", _sqlite
    elif "postgres" in engine:
        ext, writer = "sql", _postgres
    elif "mysql" in engine or "mariadb" in engine:
        ext, writer = "sql", _mysql
    else:
        raise BackupError(f"Unsupported database engine for backup: {engine}")

    stamp = timezone.now().strftime("%Y%m%d-%H%M%S")
    target = out_dir / f"{PREFIX}{label}{stamp}.{ext}.gz"
    with tempfile.NamedTemporaryFile(dir=out_dir, suffix=f".{ext}", delete=False) as tmp:
        tmp_path = Path(tmp.name)
    try:
        writer(cfg, tmp_path)
        if tmp_path.stat().st_size == 0:
            raise BackupError("Backup produced an empty file; refusing to keep it.")
        with open(tmp_path, "rb") as src, gzip.open(target, "wb", compresslevel=6) as dst:
            shutil.copyfileobj(src, dst)
    finally:
        tmp_path.unlink(missing_ok=True)
    os.chmod(target, 0o600)
    prune(out_dir, keep_days, keep=target)
    return target


def prune(out_dir, keep_days, keep=None):
    if keep_days <= 0:
        return 0
    cutoff = time.time() - keep_days * 86400
    removed = 0
    for f in Path(out_dir).glob(f"{PREFIX}*.gz"):
        if f != keep and f.stat().st_mtime < cutoff:
            f.unlink()
            removed += 1
    return removed


def run_backup(out_dir=None, trigger="manual", recipients=None, log=lambda m: None):
    """Full run: lock, backup, status, queue + try email. Returns a result dict; never raises."""
    out_dir = backup_dir(out_dir)
    keep_days = int(os.getenv("BACKUP_KEEP_DAYS", "14"))
    key = os.getenv("BACKUP_ENCRYPTION_KEY", "").strip()
    max_mb = int(os.getenv("BACKUP_EMAIL_MAX_MB", "20"))
    if recipients is None:
        recipients = backup_mail.parse_recipients(os.getenv("BACKUP_EMAIL_TO", ""))
    now = time.time()
    with backup_lock(out_dir) as got:
        if not got:
            return {"ok": False, "busy": True, "error": "Another backup is already running."}
        write_status(out_dir, last_attempt_at=now, last_trigger=trigger)
        try:
            target = create_backup(out_dir, keep_days)
        except Exception as exc:  # noqa: BLE001 - recorded and reported, scheduler must survive
            write_status(out_dir, last_error=str(exc)[:500], last_error_at=time.time())
            return {"ok": False, "error": str(exc)}
        write_status(out_dir, last_success_at=time.time(), last_file=target.name,
                     last_size=target.stat().st_size, last_error="")
        log(f"Backup written: {target} ({target.stat().st_size} bytes)")
        if recipients:
            backup_mail.enqueue(out_dir, target, recipients)
        try:
            backup_mail.flush(out_dir, log=log, key=key, max_mb=max_mb)
        except Exception as exc:  # noqa: BLE001
            log(f"Backup email skipped: {exc.__class__.__name__}")
        return {"ok": True, "file": target.name, "path": str(target)}


# ---- listing -----------------------------------------------------------------
def list_backups(out_dir=None):
    out_dir = backup_dir(out_dir)
    rows = []
    for f in sorted(out_dir.glob(f"{PREFIX}*.gz"), key=lambda p: p.stat().st_mtime, reverse=True):
        st = f.stat()
        rows.append({"name": f.name, "size": st.st_size, "mtime": st.st_mtime})
    return rows


def safe_backup_path(out_dir, name):
    """Resolve a user-supplied file name to a backup in out_dir, or None (no traversal)."""
    if not name or "/" in name or "\\" in name or not name.startswith(PREFIX) or not name.endswith(".gz"):
        return None
    path = Path(out_dir) / name
    return path if path.is_file() else None
