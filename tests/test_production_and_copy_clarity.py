"""
Verification tests for crisp screenshot copying (zero-shrinkage layout),
production security defenses (CSP, XSS escaping, auth rate limiting, folder
cleanup), health checks, and AWS/GCP deployment readiness.
"""

from __future__ import annotations

from io import BytesIO

import pytest
from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import override_settings
from PIL import Image, ImageDraw
from playwright.sync_api import sync_playwright
from rest_framework.test import APIClient

from apps.capture_engine.paginator import get_capture_folder_path, paginate_image_bytes_to_folder
from apps.screenshots.models import Screenshot
from apps.screenshots.services import (
    build_combined_copy_image,
    export_screenshot_page_bytes,
    get_screenshot_pages_info,
    save_screenshot_from_bytes,
)


def _sample_tall_windows_png(width: int = 1366, height: int = 7366) -> bytes:
    img = Image.new("RGB", (width, height), (32, 32, 36))
    draw = ImageDraw.Draw(img)
    for idx in range(height // 100):
        y = idx * 100
        color = ((idx * 37) % 180 + 50, (idx * 73) % 180 + 50, 200)
        draw.rectangle([40, y + 10, width - 40, y + 86], fill=(44, 44, 50), outline=color, width=2)
    buf = BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


@pytest.mark.django_db
def test_copy_clarity_keeps_native_pixels_and_widescreen_combined_layout():
    """
    For a tall laptop screenshot (1366x7366) with 1295px archive pages:
    - Clipboard copy pages stay <= 880px tall at 1:1 native width (1366px).
    - Combined copy PNG uses widescreen 3-col layout (landscape width >= height) without shrinking native width.
    """
    user = User.objects.create_user(username="clarity_user", password="Password123!")
    raw_bytes = _sample_tall_windows_png(1366, 7366)
    folder_name, manifest = paginate_image_bytes_to_folder(
        raw_bytes,
        capture_type="computer_screen",
        capture_mode="scrolling_window",
        viewport_width=1366,
        target_page_height=820,
    )
    ss = save_screenshot_from_bytes(
        user=user,
        raw_bytes=raw_bytes,
        filename="windows-installed-apps",
        image_format="PNG",
        capture_type="computer_screen",
        viewport_width=1366,
        viewport_height=900,
    )
    ss.capture_folder = folder_name
    ss.save(update_fields=["capture_folder", "updated_at"])

    # Scrolling window / manual capture saves screen-height <=880px pages so clipboard copy never shrinks text
    assert manifest["page_dimensions"]["height"] <= 880
    info = get_screenshot_pages_info(ss)
    assert info["pages"][0]["height"] <= 880

    p1_bytes, ctype, _ = export_screenshot_page_bytes(ss, 1)
    assert ctype == "image/png"
    with Image.open(BytesIO(p1_bytes)) as p1_img:
        assert p1_img.width == 1366
        assert p1_img.height <= 900

    # Combined grid renders landscape widescreen (cols=3 -> width >= 4000, width > height, zero shrinkage!)
    comb_bytes, comb_ctype = build_combined_copy_image(ss)
    assert comb_ctype == "image/png"
    with Image.open(BytesIO(comb_bytes)) as comb_img:
        assert comb_img.width >= 1366 * 3
        assert comb_img.width > comb_img.height


@pytest.mark.django_db
def test_security_headers_xss_json_script_rate_limit_health_and_folder_cleanup(client):
    """Verify CSP headers, XSS-safe json_script bootstrap, auth rate limiting, /health/, and Capture_XXX cleanup."""
    cache.clear()

    # 1. Health endpoint returns 200 JSON + strict CSP/Permissions headers
    health = client.get("/health/")
    assert health.status_code == 200
    assert health.json()["status"] == "healthy"
    assert "script-src 'self'" in health["Content-Security-Policy"]
    assert "display-capture=(self)" in health["Permissions-Policy"]
    assert health["Cross-Origin-Opener-Policy"] == "same-origin"

    # 2. XSS safety when username includes </script><script> injection payload
    xss_user = User.objects.create_user(
        username="u</script><script>alert(1)</script>",
        password="Password123!",
    )
    client.force_login(xss_user)
    dash = client.get("/")
    assert dash.status_code == 200
    body_html = dash.content.decode("utf-8")
    assert "</script><script>alert(1)</script>" not in body_html
    assert "\\u003C/script\\u003E" in body_html or "\\u003c/script\\u003e" in body_html
    client.logout()

    # 3. Brute-force protection blocks repeated failed login attempts with HTTP 429
    with override_settings(AUTH_RATE_LIMIT_PER_5MIN=3):
        cache.clear()
        for _ in range(3):
            r = client.post("/accounts/login/", {"username": "victim", "password": "wrong-password"})
            assert r.status_code == 200
        blocked = client.post("/accounts/login/", {"username": "victim", "password": "wrong-password"})
        assert blocked.status_code == 429
    cache.clear()

    # 4. Deleting a Screenshot cleans up orphaned Screenshots/Capture_XXX folders on disk
    raw_bytes = _sample_tall_windows_png(800, 1800)
    folder_name, _ = paginate_image_bytes_to_folder(
        raw_bytes,
        capture_type="computer_screen",
        capture_mode="scrolling_window",
        viewport_width=800,
    )
    folder_path = get_capture_folder_path(folder_name)
    assert folder_path is not None and folder_path.is_dir()

    ss = save_screenshot_from_bytes(
        user=xss_user,
        raw_bytes=raw_bytes,
        filename="cleanup-check",
        capture_type="computer_screen",
    )
    ss.capture_folder = folder_name
    ss.save(update_fields=["capture_folder", "updated_at"])

    api = APIClient()
    api.force_authenticate(user=xss_user)
    del_resp = api.delete(f"/api/screenshots/{ss.id}/")
    assert del_resp.status_code == 204
    assert not Screenshot.objects.filter(id=ss.id).exists()
    assert not folder_path.exists()


@pytest.mark.django_db(transaction=True)
def test_e2e_area_selector_use_full_and_copy_full_without_dragging(live_server, tmp_path):
    """
    Inside #areaSelectorModal (used by Scrolling Window -> Select Area and Mode 3),
    users can click 'Use Full Page' or 'Copy Full Page' without manually dragging a crop box.
    """
    user = User.objects.create_user(username="area_full_user", password="Password123!")

    normal_png = tmp_path / "normal_scroll.png"
    normal_png.write_bytes(_sample_tall_windows_png(1200, 1800))
    tall_png = tmp_path / "tall_scroll.png"
    tall_png.write_bytes(_sample_tall_windows_png(1366, 3800))

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(viewport={"width": 1440, "height": 900})
        context.grant_permissions(["clipboard-read", "clipboard-write"])
        page = context.new_page()

        page.goto(f"{live_server.url}/accounts/login/")
        page.fill("input[name='username']", "area_full_user")
        page.fill("input[name='password']", "Password123!")
        page.click("button[type='submit']")
        page.wait_for_url(f"{live_server.url}/")

        # Open Mode 3 Area Selector -> click "Use Full Page" without dragging
        page.set_input_files("#areaLocalFileInput", str(normal_png))
        page.locator("#areaSelectorModal").wait_for(state="visible", timeout=10000)
        page.click("#btnAreaSelectFull")
        page.locator("#areaSelectorModal").wait_for(state="hidden", timeout=10000)
        page.locator("#previewActiveWrap").wait_for(state="visible", timeout=10000)
        assert "1200 × 1800 px" in page.locator("#previewDimsChip").inner_text()

        # Open Mode 3 Area Selector on ultra-tall image -> click "Copy Full Page" directly without dragging
        page.set_input_files("#areaLocalFileInput", str(tall_png))
        page.locator("#areaSelectorModal").wait_for(state="visible", timeout=10000)
        page.click("#btnAreaCopyFull")
        page.locator("#areaSelectorModal").wait_for(state="hidden", timeout=10000)

        # Must copy COMPLETE full screenshot directly WITHOUT opening extra #copyPagesModal!
        page.locator(".toast.success", has_text="copied directly to clipboard").wait_for(timeout=8000)
        assert page.locator("#copyPagesModal").is_hidden()

        # Verify actual Chromium clipboard contains crisp WIDESCREEN multi-column PNG (never skinny toothpick!)
        clip_dims = page.evaluate(
            """async () => {
                const items = await navigator.clipboard.read();
                for (const it of items) {
                    if (it.types.includes('image/png')) {
                        const blob = await it.getType('image/png');
                        const bm = await createImageBitmap(blob);
                        return { width: bm.width, height: bm.height };
                    }
                }
                return null;
            }"""
        )
        assert clip_dims is not None
        assert clip_dims["width"] >= 1000
        assert clip_dims["height"] <= 2400
        assert clip_dims["height"] < 3800  # Multi-column HD layout, never raw tall 3800px strip!

        browser.close()

    shots = list(Screenshot.objects.filter(user=user).order_by("created_at"))
    assert len(shots) == 2
    assert (shots[0].width, shots[0].height) == (1200, 1800)
    assert (shots[1].width, shots[1].height) == (1366, 3800)

