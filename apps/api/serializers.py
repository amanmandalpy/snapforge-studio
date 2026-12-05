"""DRF serializers for preferences, capture jobs, screenshots, and edits."""

from __future__ import annotations

from django.conf import settings
from rest_framework import serializers

from apps.accounts.models import UserPreferences
from apps.core.security import SSRFProtectionError, sanitize_filename, validate_target_url
from apps.screenshots.models import CaptureJob, Screenshot

VIEWPORT_PRESET_MAP = {
    "desktop": (1440, 900),
    "desktop_fhd": (1920, 1080),
    "tablet": (768, 1024),
    "mobile": (390, 844),
}


class UserPreferencesSerializer(serializers.ModelSerializer):
    class Meta:
        model = UserPreferences
        fields = [
            "theme",
            "default_format",
            "default_quality",
            "default_viewport",
            "custom_width",
            "custom_height",
            "max_scroll_px",
            "max_duration_sec",
            "hide_sticky_headers",
            "wait_for_lazy_images",
            "updated_at",
        ]
        read_only_fields = ["updated_at"]


class ScreenshotSerializer(serializers.ModelSerializer):
    image_url = serializers.SerializerMethodField()
    thumbnail_url = serializers.SerializerMethodField()
    download_url = serializers.SerializerMethodField()
    capture_type_display = serializers.CharField(source="get_capture_type_display", read_only=True)

    class Meta:
        model = Screenshot
        fields = [
            "id",
            "filename",
            "image_format",
            "width",
            "height",
            "file_size",
            "source_url",
            "capture_type",
            "capture_type_display",
            "viewport_preset",
            "viewport_width",
            "viewport_height",
            "parent_screenshot",
            "is_partial",
            "partial_reason",
            "capture_folder",
            "metadata",
            "image_url",
            "thumbnail_url",
            "download_url",
            "created_at",
            "updated_at",
        ]
        read_only_fields = [
            "id",
            "image_format",
            "width",
            "height",
            "file_size",
            "source_url",
            "capture_type",
            "viewport_preset",
            "viewport_width",
            "viewport_height",
            "parent_screenshot",
            "is_partial",
            "partial_reason",
            "capture_folder",
            "metadata",
            "created_at",
            "updated_at",
        ]

    def get_image_url(self, obj: Screenshot) -> str:
        return f"/api/screenshots/{obj.id}/image/"

    def get_thumbnail_url(self, obj: Screenshot) -> str:
        return f"/api/screenshots/{obj.id}/thumbnail/"

    def get_download_url(self, obj: Screenshot) -> str:
        return f"/api/screenshots/{obj.id}/download/"

    def validate_filename(self, value: str) -> str:
        cleaned = sanitize_filename(value, default="")
        if not cleaned:
            raise serializers.ValidationError("Please provide a valid filename.")
        return cleaned


class StartCaptureSerializer(serializers.Serializer):
    target_url = serializers.CharField(max_length=2048)
    capture_mode = serializers.ChoiceField(
        choices=["auto", "full_page", "scroll_stitch", "paginated_scroll"],
        default="auto",
    )
    viewport_preset = serializers.ChoiceField(
        choices=["desktop", "desktop_fhd", "tablet", "mobile", "custom"],
        default="desktop",
    )
    viewport_width = serializers.IntegerField(min_value=320, max_value=3840, required=False)
    viewport_height = serializers.IntegerField(min_value=320, max_value=2160, required=False)
    device_scale_factor = serializers.IntegerField(min_value=1, max_value=3, required=False)
    image_format = serializers.ChoiceField(choices=["PNG", "JPG"], default="PNG")
    quality = serializers.IntegerField(min_value=10, max_value=100, default=92)
    hide_sticky_headers = serializers.BooleanField(default=True)
    wait_for_lazy_images = serializers.BooleanField(default=True)
    scroll_step_px = serializers.IntegerField(min_value=0, max_value=4000, default=0)
    scroll_delay_ms = serializers.IntegerField(min_value=50, max_value=3000, default=350)
    max_scroll_px = serializers.IntegerField(
        min_value=1000,
        max_value=max(250000, getattr(settings, "CAPTURE_MAX_SCROLL_PX", 250000)),
        default=120000,
    )
    max_duration_sec = serializers.IntegerField(
        min_value=10,
        max_value=max(300, getattr(settings, "CAPTURE_MAX_DURATION_SEC", 300)),
        default=180,
    )
    max_pages = serializers.IntegerField(
        min_value=1,
        max_value=500,
        default=getattr(settings, "CAPTURE_MAX_PAGES", 250),
    )

    def validate_target_url(self, value: str) -> str:
        try:
            return validate_target_url(value)
        except SSRFProtectionError as exc:
            raise serializers.ValidationError(str(exc)) from exc

    def validate(self, attrs: dict) -> dict:
        preset = attrs.get("viewport_preset", "desktop")
        if preset in VIEWPORT_PRESET_MAP:
            w, h = VIEWPORT_PRESET_MAP[preset]
            attrs["viewport_width"] = attrs.get("viewport_width") or w
            attrs["viewport_height"] = attrs.get("viewport_height") or h
        else:
            attrs["viewport_width"] = attrs.get("viewport_width") or 1440
            attrs["viewport_height"] = attrs.get("viewport_height") or 900

        if "device_scale_factor" not in attrs:
            attrs["device_scale_factor"] = (
                2 if (attrs.get("capture_mode") == "paginated_scroll" or preset == "desktop_fhd") else 1
            )
        return attrs


class CaptureJobSerializer(serializers.ModelSerializer):
    screenshot = ScreenshotSerializer(read_only=True)

    class Meta:
        model = CaptureJob
        fields = [
            "id",
            "target_url",
            "capture_mode",
            "viewport_preset",
            "viewport_width",
            "viewport_height",
            "device_scale_factor",
            "image_format",
            "quality",
            "status",
            "control_signal",
            "progress_percent",
            "status_message",
            "current_scroll_y",
            "total_page_height",
            "captured_height",
            "tiles_captured",
            "current_page",
            "total_pages",
            "capture_folder",
            "is_partial",
            "partial_reason",
            "error_message",
            "screenshot",
            "started_at",
            "finished_at",
            "created_at",
            "updated_at",
        ]
