"""
Background job dispatcher supporting both Celery+Redis and built-in ThreadPoolExecutor.
"""

from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor

from django.conf import settings
from django.db import close_old_connections

from .playwright_engine import execute_capture_job

logger = logging.getLogger(__name__)

_executor: ThreadPoolExecutor | None = None


def _get_executor() -> ThreadPoolExecutor:
    global _executor
    if _executor is None:
        max_workers = max(1, int(getattr(settings, "CAPTURE_WORKER_THREADS", 3)))
        _executor = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="snapforge-cap")
    return _executor


def _thread_worker(job_id: str) -> None:
    close_old_connections()
    try:
        execute_capture_job(job_id)
    finally:
        close_old_connections()


def submit_capture_job(job_id: str) -> str:
    """Dispatch a CaptureJob via Celery (if enabled) or built-in thread pool."""
    if getattr(settings, "USE_CELERY", False):
        try:
            from .tasks import run_capture_job_task

            run_capture_job_task.delay(str(job_id))
            return "celery"
        except Exception as exc:
            logger.warning("Celery dispatch unavailable (%s); falling back to thread pool.", exc)

    _get_executor().submit(_thread_worker, str(job_id))
    return "threadpool"
