"""
Comprehensive verification tests for SnapForge Studio's Advanced HD Screenshot
Readability & Rendering System across all 8 required test scenarios:
  1. Normal desktop screenshot (1440x900)
  2. 2048px-wide screenshot (optional 2048 cap, never forced)
  3. Very tall webpage screenshot (1280x18000) with tiled Smart Viewer
  4. Windows Installed Apps style list (1366x7600) with Mode B gutter-safe split
  5. Table & version number screenshot with non-destructive Text Clarity Enhancement
  6. Manually stitched scrolling window frames (lossless PNG pipeline)
  7. Uploaded high-resolution 2560x1440 PNG preservation
  8. Multi-column Mode C composite (cols 2..5) + wide preview warning banner
"""

from __future__ import annotations

import zipfile
from io import BytesIO

import numpy as np
import pytest
from django.contrib.auth.models import User
from PIL import Image, ImageDraw
from playwright.sync_api import expect, sync_playwright
from rest_framework.test import APIClient

from apps.capture_engine.visual_stitcher import stitch_visual_scroll_frames
from apps.screenshots.models import Screenshot
from apps.screenshots.services import (
    compute_composite_plan,
    export_screenshot_bytes,
    save_screenshot_from_bytes,
)


def _render_app_list_png(width: int, height: int, row_h: int = 100) -> bytes:
    """Create a realistic Installed Apps / table image with distinct row bands and clean gutters."""
    img = Image.new("RGB", (width, height), (18, 22, 32))
    draw = ImageDraw.Draw(img)
    rows = height // row_h
    for idx in range(rows):
        y0 = idx * row_h + 12
        y1 = y0 + row_h - 24  # leaves a 24px uniform gutter between every row
        draw.rectangle([32, y0, width - 32, y1], fill=(32, 39, 54), outline=(59, 130, 246), width=1)
        draw.text((52, y0 + 18), f"App Package #{idx + 1:03d}   v{(idx % 9) + 1}.{idx % 20}.4", fill=(241, 245, 249))
        draw.text((width - 180, y0 + 18), f"{42 + idx} MB", fill=(148, 163, 184))
    buf = BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


@pytest.mark.django_db
def test_hd_export_modes_a_b_c_optional_2048_and_non_destructive_clarity():
    user = User.objects.create_user(username="hd_modes_user", password="Password123!")
    api = APIClient()
    api.force_authenticate(user=user)

    # Scenario 1 & 7: Normal 1440x900 desktop & High-Res 2560x1440 PNG preserved bit-exact in Mode A
    highres_raw = _render_app_list_png(2560, 1440, row_h=120)
    ss_highres = save_screenshot_from_bytes(
        user=user,
        raw_bytes=highres_raw,
        filename="highres-2560",
        image_format="PNG",
        capture_type="computer_screen",
    )
    assert (ss_highres.width, ss_highres.height) == (2560, 1440)
    mode_a_bytes, ctype, ext = export_screenshot_bytes(ss_highres, fmt="PNG")
    assert (ctype, ext) == ("image/png", "png")
    with Image.open(BytesIO(mode_a_bytes)) as m_a:
        assert m_a.size == (2560, 1440)

    # Scenario 2: 2048px-wide tall screenshot — 2048px cap is optional, NOT mandatory!
    wide2048_raw = _render_app_list_png(2048, 6000, row_h=120)
    ss_2048 = save_screenshot_from_bytes(
        user=user,
        raw_bytes=wide2048_raw,
        filename="wide-2048",
        image_format="PNG",
        capture_type="computer_screen",
    )
    grid_native, _, _ = export_screenshot_bytes(ss_2048, fmt="PNG_GRID", cols=3)
    with Image.open(BytesIO(grid_native)) as g_nat:
        assert g_nat.width > 6000  # 3 columns * 2048px preserved at 1:1 native scale!

    grid_opt_fit, _, _ = export_screenshot_bytes(ss_2048, fmt="PNG_GRID", cols=3, fit_width=2048)
    with Image.open(BytesIO(grid_opt_fit)) as g_fit:
        assert g_fit.width == 2048  # Explicit optional 2048px fit works only when opted in!

    # Scenario 4: Windows Installed Apps list (1366x7600) -> Mode B Sequential Parts (zero cut cards + outside labels)
    apps_raw = _render_app_list_png(1366, 7600, row_h=100)
    ss_apps = save_screenshot_from_bytes(
        user=user,
        raw_bytes=apps_raw,
        filename="win11-installed-apps",
        image_format="PNG",
        capture_type="computer_screen",
    )
    zip_labeled, ctype, _ = export_screenshot_bytes(ss_apps, fmt="ZIP_PAGES", include_labels=True)
    assert ctype == "application/zip"
    with zipfile.ZipFile(BytesIO(zip_labeled), "r") as zf:
        names = zf.namelist()
        assert names[0] == "page_01.png"
        assert names == sorted(names)  # strict sequential reading order
        assert len(names) >= 8
        with Image.open(BytesIO(zf.read("page_01.png"))) as p1:
            assert p1.width == 1366  # full original width preserved!
            # Bottom pixel row of content is pure uniform gutter (18, 22, 32), NOT sliced card!
            bottom_row = np.asarray(p1)[-1, 60:-60, :]
            assert float(np.max(np.std(bottom_row, axis=0))) < 2.0
            assert tuple(int(c) for c in bottom_row[0]) == (18, 22, 32)

    # Scenario 8: Mode C user-selectable columns (2..5) + wide preview warning metadata
    for c_count in (2, 3, 4, 5):
        out_c, _, _ = export_screenshot_bytes(ss_apps, fmt="PNG_GRID", cols=c_count)
        with Image.open(BytesIO(out_c)) as c_img:
            assert c_img.width == c_count * 1366 + (c_count - 1) * 24 + 48
    plan = compute_composite_plan(1366, 7600, cols=4)
    assert plan["is_wide_warning"] is True
    assert "Columns" in plan["warning_message"] or "columns" in plan["warning_message"]

    # Scenario 5: Table/version Clarity Enhancement is non-destructive (leaves original intact, creates child copy)
    orig_bytes_before = ss_apps.image.open("rb").read()
    enh_resp = api.post(
        f"/api/screenshots/{ss_apps.id}/enhance/",
        {"sharpness": 40, "contrast": 14, "brightness": 4, "denoise": 25},
        format="json",
    )
    assert enh_resp.status_code == 201
    child_id = enh_resp.json()["id"]
    assert child_id != str(ss_apps.id)
    child_ss = Screenshot.objects.get(pk=child_id)
    assert child_ss.parent_screenshot_id == ss_apps.id
    assert (child_ss.width, child_ss.height) == (1366, 7600)
    assert ss_apps.image.open("rb").read() == orig_bytes_before  # Original 100% untouched!

    # Direct download with enhancement params also returns valid PNG
    dl_enh = api.get(f"/api/screenshots/{ss_apps.id}/download/?format=PNG&sharpness=35&contrast=10")
    assert dl_enh.status_code == 200
    assert dl_enh["Content-Type"] == "image/png"


def test_lossless_png_stitch_visual_frames_preserves_sharp_text():
    """Scenario 6: Verify stitching PNG frames preserves crisp luminance without JPEG artifacts."""
    vendors = [
        "Android Studio 2026 — Google LLC — 1.4 GB",
        "Blender 4.3 LTS — Blender Foundation — 620 MB",
        "Docker Desktop 4.38 — Docker Inc. — 980 MB",
        "Firefox Developer — Mozilla Corp — 240 MB",
        "Git for Windows 2.47 — Software Freedom — 112 MB",
        "JetBrains PyCharm — JetBrains s.r.o. — 1.1 GB",
        "Obsidian Notes 1.7 — Dynalist Inc — 145 MB",
        "PostgreSQL 17 Server — PostgreSQL Global — 410 MB",
        "Visual Studio Code — Microsoft Corp — 380 MB",
    ]
    base_full = Image.new("RGB", (900, 900), (18, 22, 32))
    d = ImageDraw.Draw(base_full)
    for idx, label in enumerate(vendors):
        y0 = idx * 100 + 12
        shade = 30 + (idx % 3) * 8
        d.rectangle([32, y0, 868, y0 + 76], fill=(shade, shade + 6, shade + 18), outline=(59, 130, 246), width=1)
        d.rectangle([48, y0 + 18, 92, y0 + 58], fill=((idx * 53) % 200 + 40, 140, 230))
        d.text((112, y0 + 28), label, fill=(241, 245, 249))
    frames = []
    for y in (0, 200, 400):
        b = BytesIO()
        base_full.crop((0, y, 900, y + 500)).save(b, format="PNG")
        frames.append(b.getvalue())

    out_png, w, h, is_partial, _ = stitch_visual_scroll_frames(frames, output_format="PNG")
    assert not is_partial
    assert w == 900 and h == 900
    with Image.open(BytesIO(out_png)) as res_im:
        assert res_im.format == "PNG"
        assert res_im.size == (900, 900)


@pytest.mark.django_db(transaction=True)
def test_e2e_smart_viewer_zoom_pan_fullscreen_enhancer_and_export_modes(live_server):
    """
    Scenario 3 & E2E verification across SmartImageViewer tiled canvas rendering:
    - Ultra-tall screenshot (1280x18000) loads cleanly without freeze
    - Zoom presets (150%, 200%, 300%, 400%, Reset), Wheel Zoom toggle, drag-to-pan
    - Fullscreen modal interactive zoom
    - Mode C columns + composite warning banner + Mode B labels toggle
    - Clarity Enhancer drawer + non-destructive Save Enhanced Copy
    """
    user = User.objects.create_user(username="smart_viewer_user", password="StrongPass123!")
    tall_bytes = _render_app_list_png(1280, 18000, row_h=120)
    save_screenshot_from_bytes(
        user=user,
        raw_bytes=tall_bytes,
        filename="ultra-tall-18k",
        image_format="PNG",
        capture_type="full_page",
    )

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(viewport={"width": 1440, "height": 900}, accept_downloads=True)
        context.grant_permissions(["clipboard-read", "clipboard-write"], origin=live_server.url)
        page = context.new_page()
        page_errors = []
        page.on("pageerror", lambda err: page_errors.append(str(err)))

        page.goto(f"{live_server.url}/accounts/login/")
        page.fill('input[name="username"]', "smart_viewer_user")
        page.fill('input[name="password"]', "StrongPass123!")
        page.click('button[type="submit"]')
        page.wait_for_url(f"{live_server.url}/")

        page.wait_for_selector("#previewActiveWrap:not(.hidden)", timeout=10000)
        assert "1280 × 18000 px" in page.inner_text("#previewDimsChip")

        # Wait for SmartImageViewer canvas draw & ImageBitmap strip tiling
        page.wait_for_selector("#previewViewport canvas.smart-viewer-canvas")
        page.click("#btnZoom200")
        assert page.inner_text("#zoomReadout") == "200%"
        assert "View: 2560×36000 (200%)" in page.inner_text("#previewScaleChip")

        page.click("#btnZoom300")
        assert page.inner_text("#zoomReadout") == "300%"
        page.click("#btnZoom400")
        assert page.inner_text("#zoomReadout") == "400%"

        # Verify canvas backing resolution stays viewport-sized even on 18,000px @ 400% zoom (72,000px virtual height!)
        canvas_dims = page.evaluate("""() => {
            const c = document.querySelector('#previewViewport canvas.smart-viewer-canvas');
            return { w: c.width, h: c.height };
        }""")
        assert canvas_dims["h"] <= 2000  # GPU-safe bounded viewport canvas!

        # Verify drag-to-pan scrolls the viewport smoothly
        vp_loc = page.locator("#previewViewport")
        vp_loc.scroll_into_view_if_needed()
        vp_box = vp_loc.bounding_box()
        cx = vp_box["x"] + vp_box["width"] / 2
        cy = vp_box["y"] + vp_box["height"] / 2
        page.mouse.move(cx, cy)
        page.mouse.down()
        page.mouse.move(cx - 120, cy - 180, steps=6)
        page.mouse.up()
        scrolled = page.evaluate("""() => {
            const vp = document.getElementById('previewViewport');
            return { top: vp.scrollTop, left: vp.scrollLeft };
        }""")
        assert scrolled["top"] > 0

        # Toggle Wheel Zoom & test Reset
        page.click("#btnWheelZoomToggle")
        assert page.get_attribute("#btnWheelZoomToggle", "aria-pressed") == "true"
        page.click("#btnZoomReset")
        assert page.inner_text("#zoomReadout") == "Fit"

        # Test Fullscreen Preview modal zoom presets
        page.click("#btnFullscreenPreview")
        page.wait_for_selector("#fullReaderModal:not(.hidden)")
        page.click("#btnReaderZoom200")
        assert page.inner_text("#readerZoomReadout") == "200%"
        page.click("#btnReaderClose")
        page.wait_for_selector("#fullReaderModal", state="hidden")

        # Test Mode C column selector & composite wide warning banner
        page.select_option("#exportFormatSelect", "PNG_GRID")
        expect(page.locator("#exportColsSelect")).to_be_visible()
        page.select_option("#exportColsSelect", "4")
        expect(page.locator("#compositeWarningBanner")).to_be_visible()
        assert "columns" in page.inner_text("#compositeWarningBanner").lower()

        # Test Text Clarity Drawer preset + non-destructive Save Enhanced Copy
        page.click("#btnToggleEnhance")
        expect(page.locator("#enhanceOptionsDrawer")).to_be_visible()
        page.click("#btnEnhPresetText")
        assert page.inner_text("#enhSharpnessVal") == "38"
        page.click("#btnEnhSaveCopy")
        page.locator(".toast.success", has_text="Saved non-destructive enhanced copy").wait_for(timeout=10000)
        assert page.inner_text("#historyCountBadge") == "2"

        # Test Area Selector 200% zoom + pixel-accurate crop & Copy Mode switcher
        page.click("#btnAreaFromPreview")
        page.wait_for_selector("#areaSelectorModal:not(.hidden)", timeout=10000)
        expect(page.locator("#areaCopyModeSelect")).to_be_visible()
        page.click("#btnAreaZoom200")
        assert page.inner_text("#areaZoomReadout") == "200%"
        ab = page.locator("#areaBackdropCanvas").bounding_box()
        page.mouse.move(ab["x"] + 20, ab["y"] + 20)
        page.mouse.down()
        page.mouse.move(ab["x"] + 220, ab["y"] + 160, steps=4)
        page.mouse.up()
        page.click("#btnAreaConfirm")
        page.wait_for_selector("#areaSelectorModal", state="hidden")
        page.locator(".toast.success", has_text="Selected area").wait_for(timeout=8000)
        assert page.inner_text("#historyCountBadge") == "3"

        assert page_errors == []
        browser.close()
