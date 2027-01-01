"""Automatic backups without cron: a tiny background thread inside the web process.

Every day at BACKUP_AUTO_TIME (default 02:00, server local time) the thread runs
``backup_service.run_backup``. If the app was switched off at that time, the
backup runs as soon as the app is back (catch-up). A failed run is retried after
30 minutes. Pending backup emails are retried every 10 minutes, so an offline
machine delivers them as soon as it reconnects.

Safe with several gunicorn workers: a lock file in the backup folder and the
shared ``status.json`` ensure one backup per slot. Disabled with BACKUP_AUTO=False,
and it never starts for management commands or tests.
"""
import logging
import os
import sys
import threading
import time
from datetime import datetime, timedelta

from django.conf import settings

logger = logging.getLogger("backup")

CHECK_EVERY = 60          # seconds between checks
STARTUP_DELAY = 45        # let the app finish booting first
RETRY_AFTER_FAILURE = 30 * 60
OUTBOX_RETRY_EVERY = 10 * 60

_started = False
_start_lock = threading.Lock()


def parse_time(value, default=(2, 0)):
    try:
        h, m = str(value).strip().split(":")
        h, m = int(h), int(m)
        if 0 <= h < 24 and 0 <= m < 60:
            return h, m
    except (ValueError, AttributeError):
        pass
    return default


def latest_slot(now, hhmm):
    """Most recent scheduled moment at or before ``now`` (a naive local datetime)."""
    slot = now.replace(hour=hhmm[0], minute=hhmm[1], second=0, microsecond=0)
    return slot if slot <= now else slot - timedelta(days=1)


def is_due(status, now_ts, hhmm, retry_after=RETRY_AFTER_FAILURE):
    """Decide whether a scheduled backup should run now. Pure function (unit tested)."""
    now = datetime.fromtimestamp(now_ts)
    slot_ts = latest_slot(now, hhmm).timestamp()
    last_ok = status.get("last_success_at") or 0
    if last_ok >= slot_ts:
        return False
    last_attempt = status.get("last_attempt_at") or 0
    if last_attempt >= slot_ts and status.get("last_error") and now_ts - last_attempt < retry_after:
        return False  # failed recently for this slot: wait before retrying
    return True


def tick(out_dir=None, now_ts=None, hhmm=None, runner=None):
    """One scheduler step. Returns 'backup', 'outbox' or None. Exposed for tests."""
    from accounts import backup_mail, backup_service

    out_dir = backup_service.backup_dir(out_dir)
    now_ts = now_ts or time.time()
    hhmm = hhmm or parse_time(getattr(settings, "BACKUP_AUTO_TIME", "02:00"))
    status = backup_service.read_status(out_dir)
    if is_due(status, now_ts, hhmm):
        result = (runner or backup_service.run_backup)(out_dir, trigger="auto")
        if result.get("ok"):
            logger.info("Automatic backup complete: %s", result.get("file"))
        elif not result.get("busy"):
            logger.error("Automatic backup failed: %s", result.get("error"))
        return "backup"
    if backup_mail.pending(out_dir) and now_ts - (status.get("outbox_tried_at") or 0) >= OUTBOX_RETRY_EVERY:
        backup_service.write_status(out_dir, outbox_tried_at=now_ts)
        key = os.getenv("BACKUP_ENCRYPTION_KEY", "").strip()
        backup_mail.flush(out_dir, log=lambda m: logger.info(m), key=key,
                          max_mb=int(os.getenv("BACKUP_EMAIL_MAX_MB", "20")))
        return "outbox"
    return None


def _loop():
    from django.db import connections

    time.sleep(STARTUP_DELAY)
    while True:
        try:
            tick()
        except Exception:  # noqa: BLE001 - the scheduler must never die
            logger.exception("Backup scheduler tick failed")
        finally:
            connections.close_all()
        time.sleep(CHECK_EVERY)


def _is_web_process():
    argv = sys.argv
    if not argv:
        return False
    prog = os.path.basename(argv[0]).lower()
    if any(name in prog for name in ("gunicorn", "uvicorn", "daphne", "waitress", "hypercorn")):
        return True
    if len(argv) > 1 and argv[1] == "runserver":
        # runserver autoreload runs the app in a child with RUN_MAIN=true
        return os.environ.get("RUN_MAIN") == "true" or "--noreload" in argv
    return False


def start():
    """Start the scheduler thread once per process (called from AccountsConfig.ready)."""
    global _started
    if not getattr(settings, "BACKUP_AUTO", False) or not _is_web_process():
        return False
    with _start_lock:
        if _started:
            return False
        _started = True
    threading.Thread(target=_loop, name="backup-scheduler", daemon=True).start()
    logger.info("Automatic backups enabled (daily at %s)", getattr(settings, "BACKUP_AUTO_TIME", "02:00"))
    return True
