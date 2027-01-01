"""Background jobs: a small durable queue plus a worker that runs inside the web process or from a command.

* Work is saved as a ``BackgroundJob`` row first, so a restart or a crash never loses it.
* A worker claims one job at a time with a single UPDATE (safe with several gunicorn workers).
* A failed job is tried again after 5 min, 30 min, 2 h and 6 h, then marked failed (and can be retried by hand).
* A job left "running" for over 15 minutes (the process died) is put back in the queue.
* Handlers are registered by kind; ``digest`` (summary emails) is the first.

Run it three ways: automatically in the web process (JOBS_AUTO, default on), as ``manage.py run_jobs --loop`` for a
separate worker, or ``manage.py run_jobs`` from cron / Windows Task Scheduler.
"""
import json
import logging
import os
import sys
import threading
import time
from datetime import timedelta

from django.conf import settings
from django.db import connections
from django.utils import timezone

from .models import BackgroundJob

logger = logging.getLogger("jobs")

BACKOFF = [timedelta(minutes=5), timedelta(minutes=30), timedelta(hours=2), timedelta(hours=6)]
MAX_ATTEMPTS = len(BACKOFF) + 1
STALE_AFTER = timedelta(minutes=15)
CHECK_EVERY = 60
STARTUP_DELAY = 60

HANDLERS = {}


def handler(kind):
    def register(fn):
        HANDLERS[kind] = fn
        return fn
    return register


class JobSkipped(Exception):
    """Raised by a handler when there is nothing to do (the job is recorded as done with this message)."""


def enqueue(key, kind, business=None, payload=None, run_after=None):
    """Add a job once: the same key never creates a second one. Returns (job, created)."""
    return BackgroundJob.objects.get_or_create(
        key=key[:120],
        defaults={"kind": kind, "business": business, "payload_json": json.dumps(payload or {}), "run_after": run_after or timezone.now()},
    )


def _claim(now):
    BackgroundJob.objects.filter(status="running", started_at__lt=now - STALE_AFTER).update(status="pending")
    for job_id in BackgroundJob.objects.filter(status="pending", run_after__lte=now).order_by("run_after", "id").values_list("id", flat=True)[:20]:
        won = BackgroundJob.objects.filter(pk=job_id, status="pending").update(status="running", started_at=now)
        if won:
            return BackgroundJob.objects.get(pk=job_id)
    return None


def run_one(now=None):
    """Run the next due job. Returns the job (finished or rescheduled) or None when the queue is empty."""
    now = now or timezone.now()
    job = _claim(now)
    if job is None:
        return None
    job.attempts += 1
    from sales import reminders  # noqa: F401 - importing it registers the "debtor_reminders" handler
    fn = HANDLERS.get(job.kind)
    try:
        if fn is None:
            raise RuntimeError(f"No handler for job kind '{job.kind}'")
        job.result = (fn(job) or "")[:300]
        job.status, job.last_error, job.finished_at = "done", "", timezone.now()
    except JobSkipped as skip:
        job.status, job.result, job.finished_at = "done", str(skip)[:300], timezone.now()
    except Exception as exc:  # noqa: BLE001 - one bad job must never stop the queue
        logger.exception("Job %s (%s) failed on attempt %s", job.pk, job.kind, job.attempts)
        job.last_error = f"{type(exc).__name__}: {exc}"[:500]
        if job.attempts >= MAX_ATTEMPTS or fn is None:
            job.status, job.finished_at = "failed", timezone.now()
        else:
            job.status = "pending"
            job.run_after = timezone.now() + BACKOFF[job.attempts - 1]
    job.save()
    return job


def run_due(limit=25):
    done = 0
    while done < limit and run_one():
        done += 1
    return done


def retry(job):
    """Put a failed job back in the queue now (from the Email summaries page)."""
    if job.status == "failed":
        job.status, job.attempts, job.run_after, job.last_error, job.finished_at = "pending", 0, timezone.now(), "", None
        job.save()
        return True
    return False


def tick(now=None):
    """One worker step: queue what is due, then run what is waiting. Exposed for tests."""
    from sales import reminders

    from . import digest

    digest.enqueue_due(now)
    reminders.enqueue_due(now)
    return run_due()


def _loop():
    time.sleep(STARTUP_DELAY)
    while True:
        try:
            tick()
        except Exception:  # noqa: BLE001
            logger.exception("Job worker tick failed")
        finally:
            connections.close_all()
        time.sleep(CHECK_EVERY)


_started = False
_lock = threading.Lock()


def _is_web_process():
    from accounts.backup_scheduler import _is_web_process as web
    return web()


def start():
    """Start the worker thread once per web process (called from AccountsConfig.ready)."""
    global _started
    if not getattr(settings, "JOBS_AUTO", True) or not _is_web_process():
        return False
    with _lock:
        if _started:
            return False
        _started = True
    threading.Thread(target=_loop, name="job-worker", daemon=True).start()
    logger.info("Background job worker started")
    return True
