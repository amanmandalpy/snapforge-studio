"""Core views: dashboard workspace and system health check."""

from __future__ import annotations

from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.db import connection
from django.http import JsonResponse
from django.shortcuts import render
from rest_framework.authtoken.models import Token

from apps.accounts.models import UserPreferences


def health_check(request):
    """Lightweight health endpoint verifying Django + Database connectivity."""
    db_ok = True
    db_error = ""
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
    except Exception as exc:  # pragma: no cover
        db_ok = False
        db_error = str(exc)

    status_code = 200 if db_ok else 503
    return JsonResponse(
        {
            "status": "healthy" if db_ok else "degraded",
            "database": "ok" if db_ok else (db_error if getattr(settings, "DEBUG", False) else "unavailable"),
        },
        status=status_code,
    )


@login_required
def dashboard_view(request):
    """Render the main SnapForge Studio SaaS application workspace."""
    prefs, _ = UserPreferences.objects.get_or_create(user=request.user)
    token, _ = Token.objects.get_or_create(user=request.user)

    app_bootstrap = {
        "user": {
            "id": request.user.id,
            "username": request.user.username,
            "email": request.user.email,
        },
        "preferences": {
            "theme": prefs.theme,
            "default_format": prefs.default_format,
            "default_quality": prefs.default_quality,
            "default_viewport": prefs.default_viewport,
            "custom_width": prefs.custom_width,
            "custom_height": prefs.custom_height,
            "max_scroll_px": prefs.max_scroll_px,
            "max_duration_sec": prefs.max_duration_sec,
            "hide_sticky_headers": prefs.hide_sticky_headers,
            "wait_for_lazy_images": prefs.wait_for_lazy_images,
        },
        "extensionToken": token.key,
    }
    return render(
        request,
        "dashboard/index.html",
        {
            "prefs": prefs,
            "app_bootstrap": app_bootstrap,
            "initial_theme": prefs.theme,
        },
    )
