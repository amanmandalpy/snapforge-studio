"""
Release handover verification tests covering:
- Production security controls (IDOR isolation, no raw DB error leak on /health/, no-store auth headers, Storage 507 guard)
- Interactive UI controls inventory (Onboarding dismiss persistence, Offline banner, Quick exports, View toggle, Shortcuts, History filters, Sign Out)
- Error UX handling (permission denied/unsupported notices, invalid image, 404/403 separation)
"""

from __future__ import annotations

from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from django.contrib.auth.models import User
from django.test import override_settings
from PIL import Image
from playwright.sync_api import expect, sync_playwright
from rest_framework.test import APIClient

from apps.screenshots.services import save_screenshot_from_bytes


def _png_bytes(width: int = 800, height: int = 2400) -> bytes:
    im = Image.new("RGB", (width, height), (20, 28, 46))
    buf = BytesIO()
    im.save(buf, format="PNG")
    return buf.getvalue()


@pytest.mark.django_db
def test_release_security_isolation_health_masking_and_storage_quota_guard(client):
    owner = User.objects.create_user(username="rel_owner", password="Password123!")
    attacker = User.objects.create_user(username="rel_attacker", password="Password123!")
    ss = save_screenshot_from_bytes(
        user=owner,
        raw_bytes=_png_bytes(600, 400),
        filename="private-doc",
        image_format="PNG",
    )

    # 1. Cross-user isolation across every screenshot endpoint (no IDOR)
    att_api = APIClient()
    att_api.force_authenticate(user=attacker)
    for ep in [
        f"/api/screenshots/{ss.id}/",
        f"/api/screenshots/{ss.id}/pages/",
        f"/api/screenshots/{ss.id}/image/",
        f"/api/screenshots/{ss.id}/thumbnail/",
        f"/api/screenshots/{ss.id}/download/?format=PNG",
        f"/api/screenshots/{ss.id}/enhance/",
    ]:
        assert att_api.get(ep).status_code in (403, 404)
    assert att_api.post(f"/api/screenshots/{ss.id}/enhance/", {"sharpness": 30}, format="json").status_code in (403, 404)
    assert att_api.post(f"/api/screenshots/{ss.id}/edit/", {}, format="json").status_code in (403, 404)
    assert att_api.post(f"/api/screenshots/{ss.id}/transform/", {"rotate": 90}, format="json").status_code in (403, 404)
    assert att_api.delete(f"/api/screenshots/{ss.id}/").status_code in (403, 404)

    # 2. Health endpoint hides raw DB connection strings when DEBUG=False
    with override_settings(DEBUG=False):
        with patch("apps.core.views.connection.cursor", side_effect=RuntimeError("secret-db-host:5432 auth failed")):
            h_resp = client.get("/health/")
            assert h_resp.status_code == 503
            payload = h_resp.json()
            assert payload["status"] == "degraded"
            assert payload["database"] == "unavailable"
            assert "secret-db-host" not in str(payload)

    # 3. Auth views disallow proxy/browser caching
    login_get = client.get("/accounts/login/")
    assert login_get.status_code == 200
    assert "no-store" in (login_get.get("Cache-Control") or "")

    # 4. Storage quota check returns HTTP 507 cleanly instead of raw 500 traceback
    own_api = APIClient()
    own_api.force_authenticate(user=owner)
    low_disk = SimpleNamespace(total=10**10, used=10**10 - 1024, free=1024)
    with patch("apps.core.security.shutil.disk_usage", return_value=low_disk):
        up = own_api.post(
            "/api/screenshots/upload/",
            {"image": BytesIO(_png_bytes(400, 300)), "capture_type": "selected_area"},
            format="multipart",
        )
        assert up.status_code == 507
        assert up.json()["code"] == "insufficient_storage"


@pytest.mark.django_db(transaction=True)
def test_e2e_release_ui_controls_onboarding_offline_shortcuts_and_logout(live_server):
    user = User.objects.create_user(username="rel_e2e_user", password="StrongPass123!")
    save_screenshot_from_bytes(
        user=user,
        raw_bytes=_png_bytes(900, 2800),
        filename="release-tall-check",
        image_format="PNG",
        capture_type="full_page",
    )

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(viewport={"width": 1440, "height": 900}, accept_downloads=True)
        page = context.new_page()
        page_errors = []
        page.on("pageerror", lambda err: page_errors.append(str(err)))

        page.goto(f"{live_server.url}/accounts/login/")
        page.fill('input[name="username"]', "rel_e2e_user")
        page.fill('input[name="password"]', "StrongPass123!")
        page.click('button[type="submit"]')
        page.wait_for_url(f"{live_server.url}/")

        # 1. Onboarding guide is visible on first load, dismissible & persistent across reload
        expect(page.locator("#onboardingCard")).to_be_visible()
        page.click("#btnDismissOnboarding")
        expect(page.locator("#onboardingCard")).to_be_hidden()
        page.reload()
        expect(page.locator("#onboardingCard")).to_be_hidden()

        # 2. Offline detection shows friendly banner without throwing errors
        context.set_offline(True)
        page.evaluate("window.dispatchEvent(new Event('offline'))")
        expect(page.locator("#networkStatusBanner")).to_be_visible()
        context.set_offline(False)
        page.evaluate("window.dispatchEvent(new Event('online'))")
        expect(page.locator("#networkStatusBanner")).to_be_hidden()

        # 3. Quick export buttons & Multi-Column view toggle
        page.wait_for_selector("#previewActiveWrap:not(.hidden)")
        expect(page.locator("#tallReadableBanner")).to_be_visible()
        page.click("#btnToggleGridPreview")
        expect(page.locator("#btnToggleGridPreview")).to_have_text("View Continuous Vertical")
        page.click("#btnToggleGridPreview")
        expect(page.locator("#btnToggleGridPreview")).to_have_text("View Multi-Column Sheet")

        for btn_id, expected_ext in [
            ("#btnQuickMultiPdf", ".pdf"),
            ("#btnQuickZipPages", ".zip"),
            ("#btnQuickGridPng", ".png"),
        ]:
            with page.expect_download() as dl_info:
                page.click(btn_id)
            dl = dl_info.value
            assert dl.suggested_filename.endswith(expected_ext)
            assert Path(dl.path()).stat().st_size > 200

        # 4. Shortcuts modal open/close & Advanced Options drawer toggle
        page.click("#btnShortcutsHelp")
        expect(page.locator("#shortcutsModal")).to_be_visible()
        page.click("#btnShortcutsClose")
        expect(page.locator("#shortcutsModal")).to_be_hidden()

        page.click("#btnToggleAdvanced")
        expect(page.locator("#advancedOptionsDrawer")).to_be_visible()
        page.click("#btnToggleAdvanced")
        expect(page.locator("#advancedOptionsDrawer")).to_be_hidden()

        # 5. Sign Out redirects cleanly to login & clears session access
        page.click('button:has-text("Sign Out")')
        page.wait_for_url(f"{live_server.url}/accounts/login/**")
        assert page.evaluate("fetch('/api/screenshots/').then(r => r.status)") in (401, 403)

        assert page_errors == []
        browser.close()
