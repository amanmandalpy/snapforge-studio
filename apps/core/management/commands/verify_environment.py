"""Management command to verify database, media directory, and Playwright Chromium readiness."""

from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import connection
from playwright.sync_api import sync_playwright


class Command(BaseCommand):
    help = "Verify PostgreSQL/database connectivity, media storage writability, and Playwright Chromium launch."

    def handle(self, *args, **options):
        self.stdout.write("Checking database connection...")
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
        self.stdout.write(self.style.SUCCESS(f"Database OK ({settings.DATABASES['default']['ENGINE']})"))

        media_dir = settings.MEDIA_ROOT
        media_dir.mkdir(parents=True, exist_ok=True)
        probe = media_dir / ".write_probe"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        self.stdout.write(self.style.SUCCESS(f"Media directory writable ({media_dir})"))

        self.stdout.write("Launching Playwright Chromium...")
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            ver = browser.version
            browser.close()
        self.stdout.write(self.style.SUCCESS(f"Playwright Chromium OK (v{ver})"))
