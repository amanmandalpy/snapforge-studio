from django.contrib import admin

from .models import CaptureJob, Screenshot


@admin.register(Screenshot)
class ScreenshotAdmin(admin.ModelAdmin):
    list_display = ("filename", "user", "capture_type", "image_format", "width", "height", "file_size", "created_at")
    list_filter = ("capture_type", "image_format", "is_partial")
    search_fields = ("filename", "source_url", "user__username")
    readonly_fields = ("id", "created_at", "updated_at")


@admin.register(CaptureJob)
class CaptureJobAdmin(admin.ModelAdmin):
    list_display = ("id", "user", "target_url", "capture_mode", "status", "progress_percent", "created_at")
    list_filter = ("status", "capture_mode", "is_partial")
    search_fields = ("target_url", "user__username")
    readonly_fields = ("id", "created_at", "updated_at")
