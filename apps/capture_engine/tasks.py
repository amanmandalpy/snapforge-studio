"""Celery task wrapper for distributed/Redis background capture processing."""

from __future__ import annotations

from celery import shared_task

from .playwright_engine import execute_capture_job


@shared_task(bind=True, name="capture_engine.run_capture_job")
def run_capture_job_task(self, job_id: str) -> str:
    job = execute_capture_job(job_id)
    return str(job.status)
