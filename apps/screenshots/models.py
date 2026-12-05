"""Database models for Screenshots and CaptureJobs."""

from __future__ import annotations

import uuid
from pathlib import Path

from django.conf import settings
from django.db import models
from django.db.models.signals import post_delete
from django.dispatch import receiver


def screenshot_upload_path(instance: "Screenshot", filename: str) -> str:
    ext = Path(filename).suffix.lower() or f".{instance.image_format.lower()}"
    return f"screenshots/{instance.user_id}/{instance.id}{ext}"


def thumbnail_upload_path(instance: "Screenshot", filename: str) -> str:
    return f"thumbnails/{instance.user_id}/{instance.id}_thumb.jpg"


class Screenshot(models.Model):
    """Metadata and media reference for every captured or edited screenshot."""

    CAPTURE_TYPE_CHOICES = [
        ("full_page", "Full Webpage"),
        ("scroll_stitch", "Auto Scroll & Stitch"),
        ("paginated_scroll", "Paginated Auto-Scroll"),
        ("computer_screen", "Computer Screen"),
        ("selected_area", "Selected Area"),
        ("extension", "Chrome Extension"),
        ("edited", "Edited Screenshot"),
    ]

    FORMAT_CHOICES = [
        ("PNG", "PNG"),
        ("JPG", "JPG"),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="screenshots",
        db_index=True,
    )
    filename = models.CharField(max_length=255, db_index=True)
    image = models.ImageField(upload_to=screenshot_upload_path, max_length=500)
    thumbnail = models.ImageField(
        upload_to=thumbnail_upload_path,
        max_length=500,
        blank=True,
        null=True,
    )
    image_format = models.CharField(max_length=10, choices=FORMAT_CHOICES, default="PNG")
    width = models.PositiveIntegerField(default=0)
    height = models.PositiveIntegerField(default=0)
    file_size = models.BigIntegerField(default=0)
    source_url = models.URLField(max_length=2048, blank=True, default="")
    capture_type = models.CharField(
        max_length=32,
        choices=CAPTURE_TYPE_CHOICES,
        default="full_page",
        db_index=True,
    )
    viewport_preset = models.CharField(max_length=32, blank=True, default="desktop")
    viewport_width = models.PositiveIntegerField(default=1440)
    viewport_height = models.PositiveIntegerField(default=900)
    parent_screenshot = models.ForeignKey(
        "self",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="derived_edits",
    )
    is_partial = models.BooleanField(default=False)
    partial_reason = models.CharField(max_length=500, blank=True, default="")
    capture_folder = models.CharField(max_length=255, blank=True, default="")
    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["user", "-created_at"], name="idx_ss_user_newest"),
            models.Index(fields=["user", "created_at"], name="idx_ss_user_oldest"),
            models.Index(fields=["user", "capture_type"], name="idx_ss_user_type"),
            models.Index(fields=["user", "filename"], name="idx_ss_user_filename"),
        ]

    def __str__(self) -> str:
        return f"{self.filename} ({self.width}x{self.height} {self.image_format})"

    @property
    def extension(self) -> str:
        return "jpg" if self.image_format.upper() in {"JPG", "JPEG"} else "png"


@receiver(post_delete, sender=Screenshot)
def delete_screenshot_files(sender, instance: Screenshot, **kwargs):
    """Remove stored image, thumbnail, and orphaned Capture_XXX folders on delete."""
    if instance.image:
        instance.image.delete(save=False)
    if instance.thumbnail:
        instance.thumbnail.delete(save=False)

    folder_name = getattr(instance, "capture_folder", "")
    if folder_name:
        still_used = (
            Screenshot.objects.filter(capture_folder=folder_name).exclude(pk=instance.pk).exists()
            or CaptureJob.objects.filter(capture_folder=folder_name).exists()
        )
        if not still_used:
            from apps.capture_engine.paginator import cleanup_capture_folder

            cleanup_capture_folder(folder_name)


class CaptureJob(models.Model):
    """Tracks asynchronous Playwright / Scroll-Stitch capture jobs and live control signals."""

    CAPTURE_MODE_CHOICES = [
        ("auto", "Auto (Full-Page / Smart Scroll)"),
        ("full_page", "Playwright Full Page"),
        ("scroll_stitch", "Automatic Scroll & Stitch"),
        ("paginated_scroll", "Intelligent Paginated Auto-Scroll (Zero-Overlap)"),
    ]

    STATUS_CHOICES = [
        ("queued", "Queued"),
        ("validating", "Validating URL"),
        ("loading", "Loading Page"),
        ("waiting_assets", "Waiting for Fonts & Images"),
        ("scrolling", "Auto-Scrolling & Capturing"),
        ("stitching", "Stitching Sections"),
        ("saving", "Saving Screenshot"),
        ("paused", "Paused"),
        ("completed", "Completed"),
        ("partial", "Completed (Partial / Truncated)"),
        ("cancelled", "Cancelled"),
        ("failed", "Failed"),
    ]

    CONTROL_CHOICES = [
        ("run", "Run"),
        ("pause", "Pause"),
        ("cancel", "Cancel"),
    ]

    TERMINAL_STATUSES = {"completed", "partial", "cancelled", "failed"}

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="capture_jobs",
        db_index=True,
    )
    screenshot = models.OneToOneField(
        Screenshot,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="capture_job",
    )
    target_url = models.URLField(max_length=2048)
    capture_mode = models.CharField(max_length=32, choices=CAPTURE_MODE_CHOICES, default="auto")
    viewport_preset = models.CharField(max_length=32, default="desktop")
    viewport_width = models.PositiveIntegerField(default=1440)
    viewport_height = models.PositiveIntegerField(default=900)
    device_scale_factor = models.PositiveSmallIntegerField(default=1)
    image_format = models.CharField(max_length=10, choices=Screenshot.FORMAT_CHOICES, default="PNG")
    quality = models.PositiveSmallIntegerField(default=92)
    hide_sticky_headers = models.BooleanField(default=True)
    wait_for_lazy_images = models.BooleanField(default=True)
    scroll_step_px = models.PositiveIntegerField(default=0)
    scroll_delay_ms = models.PositiveIntegerField(default=350)
    max_scroll_px = models.PositiveIntegerField(default=120000)
    max_duration_sec = models.PositiveSmallIntegerField(default=180)
    max_pages = models.PositiveIntegerField(default=250)

    status = models.CharField(max_length=24, choices=STATUS_CHOICES, default="queued", db_index=True)
    control_signal = models.CharField(max_length=16, choices=CONTROL_CHOICES, default="run")
    progress_percent = models.PositiveSmallIntegerField(default=0)
    status_message = models.CharField(max_length=500, blank=True, default="Queued for capture...")
    current_scroll_y = models.PositiveIntegerField(default=0)
    total_page_height = models.PositiveIntegerField(default=0)
    captured_height = models.PositiveIntegerField(default=0)
    tiles_captured = models.PositiveIntegerField(default=0)
    current_page = models.PositiveIntegerField(default=0)
    total_pages = models.PositiveIntegerField(default=0)
    capture_folder = models.CharField(max_length=255, blank=True, default="")
    is_partial = models.BooleanField(default=False)
    partial_reason = models.CharField(max_length=500, blank=True, default="")
    error_message = models.TextField(blank=True, default="")

    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["user", "-created_at"], name="idx_job_user_newest"),
            models.Index(fields=["status", "created_at"], name="idx_job_status_created"),
        ]

    def __str__(self) -> str:
        return f"CaptureJob({self.id}, {self.status}, {self.target_url})"

    @property
    def is_terminal(self) -> bool:
        return self.status in self.TERMINAL_STATUSES
