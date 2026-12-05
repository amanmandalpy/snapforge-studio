"""
Isolated test settings for SnapForge Studio.

Uses PostgreSQL when USE_POSTGRES_IN_TESTS=1 is provided, otherwise uses an
isolated temporary SQLite database and temp MEDIA_ROOT for offline/unit test runs.
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

os.environ.setdefault("DJANGO_DEBUG", "True")
os.environ.setdefault("DJANGO_SECRET_KEY", "test-only-ephemeral-secret-key-for-pytest")

from .settings import *  # noqa: F401, F403

DEBUG = True

if os.environ.get("USE_POSTGRES_IN_TESTS", "").lower() not in {"1", "true", "yes"}:
    _sqlite_test_path = str(Path(tempfile.gettempdir()) / "snapforge_pytest_db.sqlite3")
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": _sqlite_test_path,
            "TEST": {
                "NAME": _sqlite_test_path,
            },
            "OPTIONS": {
                "timeout": 30,
            },
        }
    }

MEDIA_ROOT = Path(tempfile.mkdtemp(prefix="snapforge_test_media_"))
SCREENSHOTS_OUTPUT_DIR = Path(tempfile.mkdtemp(prefix="snapforge_test_captures_"))
USE_CELERY = False

# Disable throttling noise in fast unit tests unless a test explicitly checks throttling
REST_FRAMEWORK = {
    **REST_FRAMEWORK,  # noqa: F405
    "DEFAULT_THROTTLE_RATES": {
        "anon": "1000/minute",
        "user": "1000/minute",
        "capture": "1000/minute",
        "upload": "1000/minute",
    },
}

PASSWORD_HASHERS = [
    "django.contrib.auth.hashers.MD5PasswordHasher",
]
