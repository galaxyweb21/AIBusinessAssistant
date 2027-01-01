"""Offline-tolerant emailing of database backups.

Backups are always written to local disk first. Emailing is best effort: the
backup is placed in an *outbox* (a small JSON file per backup, next to the
backups) and delivered when the mail server is reachable. With no internet
connection, a wrong password or an SMTP outage nothing raises: the item simply
stays pending and is retried on the next run (``backup_database`` or
``backup_database --flush-outbox``).

Only the newest pending backup is sent; older pending ones are superseded (their
files remain on disk) so a laptop that was offline for a week does not flood the
mailbox when it reconnects.

Env: BACKUP_EMAIL_TO (comma separated), BACKUP_EMAIL_MAX_MB (default 20),
BACKUP_ENCRYPTION_KEY (optional Fernet key; encrypts the *attachment*).
"""
import json
import logging
import smtplib
import socket
import time
from pathlib import Path

from django.conf import settings
from django.core.mail import EmailMessage, get_connection

logger = logging.getLogger("backup")

OUTBOX = "outbox"


def parse_recipients(value):
    return [a.strip() for a in (value or "").replace(";", ",").split(",") if a.strip()]


def enqueue(out_dir, backup_path, recipients):
    box = Path(out_dir) / OUTBOX
    box.mkdir(parents=True, exist_ok=True)
    item = box / f"{Path(backup_path).name}.json"
    item.write_text(json.dumps({
        "file": str(backup_path), "recipients": list(recipients),
        "created": time.time(), "attempts": 0, "last_error": "",
    }), encoding="utf-8")
    return item


def pending(out_dir):
    box = Path(out_dir) / OUTBOX
    return sorted(box.glob("*.json")) if box.exists() else []


def smtp_reachable(timeout=5):
    """True when the configured SMTP server accepts a TCP connection."""
    host, port = getattr(settings, "EMAIL_HOST", ""), getattr(settings, "EMAIL_PORT", 587)
    if not host:
        return False
    try:
        with socket.create_connection((host, int(port)), timeout=timeout):
            return True
    except OSError:
        return False


def encrypt_bytes(data, key):
    from cryptography.fernet import Fernet
    return Fernet(key.encode() if isinstance(key, str) else key).encrypt(data)


def decrypt_bytes(data, key):
    from cryptography.fernet import Fernet
    return Fernet(key.encode() if isinstance(key, str) else key).decrypt(data)


def _load(item):
    try:
        return json.loads(item.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _build_message(path, recipients, key, max_mb):
    size_mb = path.stat().st_size / (1024 * 1024)
    msg = EmailMessage(
        subject=f"Database backup {path.name}",
        body=(f"Automated database backup: {path.name} ({size_mb:.1f} MB).\n"
              "Keep this file safe: it contains your business data.\n"),
        from_email=settings.DEFAULT_FROM_EMAIL,
        to=recipients,
    )
    if size_mb > max_mb:
        msg.body += (f"\nThe file is larger than the {max_mb} MB email limit, so it is NOT attached. "
                     "It is stored on the server in the backups folder.\n")
        return msg
    data = path.read_bytes()
    name = path.name
    if key:
        data, name = encrypt_bytes(data, key), path.name + ".enc"
        msg.body += "\nThe attachment is encrypted (python manage.py backup_database --decrypt FILE).\n"
    msg.attach(name, data, "application/octet-stream")
    return msg


def flush(out_dir, log=print, key="", max_mb=20):
    """Try to deliver the outbox. Never raises; returns (sent, still_pending)."""
    items = pending(out_dir)
    if not items:
        return 0, 0
    entries = [(i, _load(i)) for i in items]
    entries = [(i, e) for i, e in entries if e]
    entries.sort(key=lambda ie: ie[1].get("created", 0))
    if not entries:
        return 0, 0
    # Only the newest is worth sending; drop superseded items (files stay on disk).
    for item, _ in entries[:-1]:
        item.unlink(missing_ok=True)
    item, entry = entries[-1]
    path = Path(entry["file"])
    if not path.exists():
        item.unlink(missing_ok=True)
        return 0, 0

    def defer(reason):
        entry["attempts"] = entry.get("attempts", 0) + 1
        entry["last_error"] = reason[:300]
        item.write_text(json.dumps(entry), encoding="utf-8")
        logger.info("Backup email pending (%s)", reason)
        log(f"Backup email pending: {reason}. It will be sent automatically when possible.")
        return 0, 1

    if not getattr(settings, "EMAIL_HOST", ""):
        return defer("email (EMAIL_HOST) is not configured")
    if not smtp_reachable():
        return defer("no connection to the mail server")
    try:
        msg = _build_message(path, entry["recipients"], key, max_mb)
        msg.connection = get_connection(fail_silently=False)
        msg.send()
    except (OSError, smtplib.SMTPException, ValueError) as exc:
        return defer(f"send failed: {exc.__class__.__name__}")
    item.unlink(missing_ok=True)
    log(f"Backup emailed to {', '.join(entry['recipients'])}")
    return 1, 0
