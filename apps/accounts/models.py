"""User preference models for SnapForge Studio."""

from __future__ import annotations

from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models


class UserPreferences(models.Model):
    """Stores per-user UI theme, capture defaults, and scroll-engine guardrails."""

    THEME_CHOICES = [
        ("dark", "Dark Mode"),
        ("light", "Light Mode"),
    ]
    FORMAT_CHOICES = [
        ("PNG", "PNG"),
        ("JPG", "JPG"),
    ]
    VIEWPORT_CHOICES = [
        ("desktop", "Desktop (1440×900)"),
        ("desktop_fhd", "Full HD (1920×1080)"),
        ("tablet", "Tablet (768×1024)"),
        ("mobile", "Mobile (390×844)"),
        ("custom", "Custom Dimensions"),
    ]

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="preferences",
    )
    theme = models.CharField(max_length=12, choices=THEME_CHOICES, default="dark")
    default_format = models.CharField(max_length=8, choices=FORMAT_CHOICES, default="PNG")
    default_quality = models.PositiveSmallIntegerField(
        default=92,
        validators=[MinValueValidator(10), MaxValueValidator(100)],
    )
    default_viewport = models.CharField(max_length=16, choices=VIEWPORT_CHOICES, default="desktop")
    custom_width = models.PositiveIntegerField(
        default=1440,
        validators=[MinValueValidator(320), MaxValueValidator(3840)],
    )
    custom_height = models.PositiveIntegerField(
        default=900,
        validators=[MinValueValidator(320), MaxValueValidator(2160)],
    )
    max_scroll_px = models.PositiveIntegerField(
        default=120000,
        validators=[MinValueValidator(2000), MaxValueValidator(250000)],
    )
    max_duration_sec = models.PositiveSmallIntegerField(
        default=180,
        validators=[MinValueValidator(10), MaxValueValidator(300)],
    )
    hide_sticky_headers = models.BooleanField(default=True)
    wait_for_lazy_images = models.BooleanField(default=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "User Preferences"
        verbose_name_plural = "User Preferences"

    def __str__(self) -> str:
        return f"Preferences({self.user.username})"
