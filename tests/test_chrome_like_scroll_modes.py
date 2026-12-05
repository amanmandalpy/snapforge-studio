"""
Comprehensive Playwright + Chromium verification tests for the Chrome-like
Automatic Full-Page Capture (Mode A) and Interactive Manual Scroll & Drag
Capture Engine (Mode B) across both Django Web App and Chrome Extension MV3.
"""

from __future__ import annotations

import json
import re
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from django.contrib.auth.models import User
from PIL import Image
from playwright.sync_api import sync_playwright
from rest_framework.test import APIClient

from apps.capture_engine.interactive_session import ManualCaptureSessionManager
from apps.capture_engine.playwright_engine import execute_capture_job
from apps.screenshots.models import CaptureJob, Screenshot
from tests.test_capture_engine import _serve_html_hook
from tests.test_paginated_capture_engine import (
    _render_apps_dashboard_html,
    _scan_card_tags_in_png,
)

BASE_DIR = Path(__file__).resolve().parent.parent


def _scan_card_ids_in_bytes(png_bytes: bytes, *, two_columns: bool = True, dpr: int = 1) -> list[int]:
    """Extract ordered app card IDs encoded in RGB(hi, lo, 210) markers."""
    tmp = BytesIO(png_bytes)
    with Image.open(tmp) as im:
        arr = np.asarray(im.convert("RGB"))
    h, w = arr.shape[:2]
    sample_xs = [min(w - 10, 72 * dpr)]
    if two_columns:
        sample_xs.append(min(w - 10, (w // 2) + 48 * dpr))

    ids: list[int] = []
    for sx in sample_xs:
        col_px = arr[:, sx, :]
        mask = (
            (col_px[:, 2] >= 204)
            & (col_px[:, 2] <= 216)
            & (col_px[:, 0] >= 25)
            & (col_px[:, 1] >= 25)
        )
        y = 0
        while y < h:
            if not mask[y]:
                y += 1
                continue
            start_y = y
            while y < h and mask[y]:
                y += 1
            if (y - start_y) >= 12 * dpr:
                mid = col_px[(start_y + y) // 2]
                app_id = ((int(mid[0]) - 25) << 7) | (int(mid[1]) - 25)
                ids.append(app_id)
    return ids


@pytest.mark.django_db
def test_mode_a_capture_full_page_50_plus_viewports_continuous_png():
    """Mode A continuous full-page capture handles 52+ viewports with zero missing or duplicate cards."""
    num_apps = 340
    vw, vh, dpr = 1280, 640, 1
    card_h = 180
    html = _render_apps_dashboard_html(
        num_apps,
        internal_scroller=False,
        two_columns=True,
        card_height_px=card_h,
        sticky_header=True,
    )
    url = "https://modea.snapforge.test/52-viewports"
    user = User.objects.create_user(username="modea_user", password="Password123!")

    job = CaptureJob.objects.create(
        user=user,
        target_url=url,
        capture_mode="full_page",
        viewport_preset="custom",
        viewport_width=vw,
        viewport_height=vh,
        device_scale_factor=dpr,
        image_format="PNG",
        hide_sticky_headers=True,
        wait_for_lazy_images=False,
        scroll_delay_ms=10,
        max_scroll_px=300000,
        max_duration_sec=240,
    )

    result_job = execute_capture_job(
        str(job.id),
        context_hook=_serve_html_hook({url: html}),
        skip_ssrf_for_hook=True,
    )

    assert result_job.status == "completed", (
        f"Failed: {result_job.error_message} / {result_job.partial_reason}"
    )
    assert result_job.is_partial is False, f"Unexpected partial cap: {result_job.partial_reason}"
    shot = Screenshot.objects.filter(user=user).order_by("-created_at").first()
    assert shot is not None
    assert shot.width == vw
    assert shot.height > 32000, f"Expected >50 viewports (>32,000px), got {shot.height}px"
    assert shot.height >= vh * 50

    found, clipped = _scan_card_tags_in_png(
        Path(shot.image.path),
        two_columns=True,
        dpr=dpr,
        expected_card_px=card_h - 44,
    )
    found_ids = [cid for cid, _ in found]
    assert len(found_ids) == num_apps, f"Expected {num_apps} unique cards, found {len(found_ids)}"
    assert set(found_ids) == set(range(1, num_apps + 1))
    assert not clipped, f"Cards unexpectedly clipped: {clipped[:5]}"


@pytest.mark.django_db
@pytest.mark.parametrize("internal_scroller", [False, True])
def test_mode_b_manual_scroll_session_window_and_internal_container(internal_scroller):
    """
    Mode B ManualCaptureSession handles both normal window scrolling and nested
    overflow containers with wheel steps, pause/resume, scrollbar jump to bottom,
    explicit Capture Current View, Reset, and clean zero-duplicate stitching.
    """
    num_apps = 24
    url = f"https://modeb.snapforge.test/{'nested' if internal_scroller else 'window'}"
    html = _render_apps_dashboard_html(
        num_apps,
        internal_scroller=internal_scroller,
        two_columns=True,
        card_height_px=180,
        sticky_header=True,
    )
    user = User.objects.create_user(
        username=f"manual_{'nested' if internal_scroller else 'win'}",
        password="Password123!",
    )

    mgr = ManualCaptureSessionManager()
    session, init_state = mgr.create_session(
        user_id=user.id,
        target_url=url,
        viewport_width=1280,
        viewport_height=640,
        viewport_preset="custom",
        device_scale_factor=1,
        hide_sticky_headers=True,
        context_hook=_serve_html_hook({url: html}),
        skip_ssrf=True,
    )

    try:
        expected_mode = "element" if internal_scroller else "window"
        assert init_state["scroll_mode"] == expected_mode
        assert init_state["scroll_y"] == 0
        assert init_state["tiles_count"] == 1
        assert init_state["max_scroll_y"] > 800

        # Scroll down manually in overlapping increments
        s1 = session.scroll_to(420, auto_capture=True)
        assert s1["scroll_y"] == 420
        assert s1["tiles_count"] == 2

        # Pause Capture -> scrolling must move view WITHOUT recording extra frame
        paused_state = session.control("pause")
        assert paused_state["status"] == "paused"
        s_while_paused = session.scroll_to(780, auto_capture=True)
        assert s_while_paused["tiles_count"] == 2

        # Resume Capture -> Capture Current View records y=780
        resumed_state = session.control("resume")
        assert resumed_state["status"] == "capturing"
        snap_state = session.capture_current_view()
        assert snap_state["tiles_count"] == 3

        # Jump via scrollbar drag directly to bottom
        bottom_state = session.scroll_to(s1["max_scroll_y"], auto_capture=True)
        assert bottom_state["is_at_bottom"] is True
        assert bottom_state["tiles_count"] >= 4

        stitched = session.finish(image_format="PNG", quality=92)
        assert stitched["width"] == 1280
        assert stitched["height"] > 1200

        # Stitched result must have zero duplicate cards (each card ID appears at most once)
        card_ids = _scan_card_ids_in_bytes(stitched["image_bytes"], two_columns=True, dpr=1)
        assert len(card_ids) >= 14
        assert len(card_ids) == len(set(card_ids)), f"Duplicate card IDs found: {card_ids}"

        # Also verify contiguous scroll test + Reset Capture cleanly returns to top
        session2, s2_init = mgr.create_session(
            user_id=user.id,
            target_url=url,
            viewport_width=1280,
            viewport_height=640,
            viewport_preset="custom",
            device_scale_factor=1,
            hide_sticky_headers=True,
            context_hook=_serve_html_hook({url: html}),
            skip_ssrf=True,
        )
        assert s2_init["tiles_count"] == 1
        session2.scroll_to(400, auto_capture=True)
        session2.scroll_to(800, auto_capture=True)
        reset_state = session2.control("reset")
        assert reset_state["scroll_y"] == 0
        assert reset_state["tiles_count"] == 1
        session2.close()
    finally:
        mgr.close_all_for_user(user.id)


@pytest.mark.django_db
def test_mode_b_manual_rest_api_full_lifecycle(monkeypatch):
    """Verify REST endpoints /api/captures/manual/* including Reset, Pause, Resume, Cancel & Finish."""
    user = User.objects.create_user(username="api_manual_user", password="Password123!")
    url = "https://modeb-api.snapforge.test/apps"
    html = _render_apps_dashboard_html(18, internal_scroller=False, card_height_px=180)

    local_mgr = ManualCaptureSessionManager()
    orig_create = local_mgr.create_session

    def patched_create(**kwargs):
        kwargs["context_hook"] = _serve_html_hook({url: html})
        kwargs["skip_ssrf"] = True
        return orig_create(**kwargs)

    monkeypatch.setattr(local_mgr, "create_session", patched_create)
    monkeypatch.setattr("apps.api.views.manual_session_manager", local_mgr)

    client = APIClient()
    client.force_authenticate(user=user)

    try:
        # 1. Cancel lifecycle
        r_start = client.post(
            "/api/captures/manual/start/",
            {"target_url": url, "viewport_width": 1280, "viewport_height": 640},
            format="json",
        )
        assert r_start.status_code == 201
        sid1 = r_start.json()["session_id"]

        r_cancel = client.post(f"/api/captures/manual/{sid1}/control/", {"action": "cancel"}, format="json")
        assert r_cancel.status_code == 200
        assert r_cancel.json()["status"] == "cancelled"

        # 2. Full capture -> scroll -> pause -> resume -> view snap -> reset -> complete scroll -> finish
        r_start2 = client.post(
            "/api/captures/manual/start/",
            {"target_url": url, "viewport_width": 1280, "viewport_height": 640},
            format="json",
        )
        assert r_start2.status_code == 201
        sid2 = r_start2.json()["session_id"]
        max_y = r_start2.json()["max_scroll_y"]

        assert client.post(
            f"/api/captures/manual/{sid2}/scroll/", {"scroll_y": 360, "auto_capture": True}, format="json"
        ).status_code == 200
        assert client.post(f"/api/captures/manual/{sid2}/control/", {"action": "pause"}, format="json").json()["status"] == "paused"
        assert client.post(f"/api/captures/manual/{sid2}/control/", {"action": "resume"}, format="json").json()["status"] == "capturing"
        assert client.post(f"/api/captures/manual/{sid2}/capture-view/", {}, format="json").status_code == 200
        assert client.post(f"/api/captures/manual/{sid2}/control/", {"action": "reset"}, format="json").json()["tiles_count"] == 1

        # Capture full overlapping path after reset
        y = 480
        while y < max_y:
            assert client.post(
                f"/api/captures/manual/{sid2}/scroll/", {"scroll_y": y, "auto_capture": True}, format="json"
            ).status_code == 200
            y += 480
        r_bot = client.post(
            f"/api/captures/manual/{sid2}/scroll/", {"scroll_y": max_y, "auto_capture": True}, format="json"
        )
        assert r_bot.status_code == 200
        assert r_bot.json()["is_at_bottom"] is True

        r_fin = client.post(f"/api/captures/manual/{sid2}/finish/", {"image_format": "PNG"}, format="json")
        assert r_fin.status_code == 201
        fin_data = r_fin.json()
        assert fin_data["capture_type"] == "scroll_stitch"
        assert fin_data["height"] > 1200

        assert Screenshot.objects.filter(id=fin_data["id"], user=user).exists()
        assert fin_data["capture_folder"].startswith("Capture_")
    finally:
        local_mgr.close_all_for_user(user.id)


@pytest.mark.django_db(transaction=True)
def test_e2e_dashboard_mode_b_manual_modal_ui_in_chromium(live_server, monkeypatch):
    """
    End-to-end Playwright test clicking Mode B 'Start Scrolling Capture (Manual)'
    inside the real Django dashboard, testing mouse wheel, PageDown, Jump to Bottom,
    Pause/Resume/Capture View/Reset/Finish controls, and verifying saved result.
    """
    user = User.objects.create_user(username="ui_manual_user", password="Password123!")
    url = "https://ui-manual.snapforge.test/apps"
    html = _render_apps_dashboard_html(14, internal_scroller=False, card_height_px=180)

    local_mgr = ManualCaptureSessionManager()
    orig_create = local_mgr.create_session

    def patched_create(**kwargs):
        kwargs["context_hook"] = _serve_html_hook({url: html})
        kwargs["skip_ssrf"] = True
        return orig_create(**kwargs)

    monkeypatch.setattr(local_mgr, "create_session", patched_create)
    monkeypatch.setattr("apps.api.views.manual_session_manager", local_mgr)

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            context = browser.new_context(viewport={"width": 1440, "height": 900})
            page = context.new_page()

            page.goto(f"{live_server.url}/accounts/login/")
            page.fill("input[name='username']", "ui_manual_user")
            page.fill("input[name='password']", "Password123!")
            page.click("button[type='submit']")
            page.wait_for_url(f"{live_server.url}/")

            # Verify Mode A button label and click Mode B button
            assert page.locator("#btnStartUrlCapture").inner_text().strip() == "Capture Full Page"
            page.fill("#urlInput", url)
            page.click("#btnStartManualScroll")

            modal = page.locator("#manualScrollModal")
            modal.wait_for(state="visible", timeout=20000)
            page.wait_for_function(
                "() => document.querySelector('#manualLiveFrameImg')?.getAttribute('src')?.startsWith('data:image/')",
                timeout=15000,
            )

            # Verify all explicit control buttons exist
            for selector in [
                "#btnManualStart",
                "#btnManualCaptureView",
                "#btnManualPause",
                "#btnManualReset",
                "#btnManualFinish",
                "#btnManualCancel",
            ]:
                assert page.locator(selector).count() == 1

            # Mouse wheel scroll over interactive stage
            stage_box = page.locator("#manualScrollStage").bounding_box()
            assert stage_box is not None
            page.mouse.move(stage_box["x"] + 200, stage_box["y"] + 200)
            page.mouse.wheel(0, 420)
            page.wait_for_function(
                "() => (document.getElementById('manualTilesCountChip')?.textContent || '').includes('Captured Views: 2')",
                timeout=10000,
            )

            # PageDown button / keyboard navigation
            page.click("#btnManualPageDown")
            page.wait_for_timeout(500)

            # Pause -> Resume -> Capture View
            page.click("#btnManualPause")
            page.locator("#btnManualResume").wait_for(state="visible", timeout=5000)
            page.click("#btnManualResume")
            page.locator("#btnManualPause").wait_for(state="visible", timeout=5000)
            page.click("#btnManualCaptureView")
            page.wait_for_timeout(400)

            # Drag to bottom button
            page.click("#btnManualJumpBottom")
            page.wait_for_function(
                "() => !document.getElementById('manualBottomBadge')?.classList.contains('hidden')",
                timeout=10000,
            )

            # Finish & Stitch
            page.click("#btnManualFinish")
            modal.wait_for(state="hidden", timeout=20000)
            page.locator("#previewActiveWrap").wait_for(state="visible", timeout=20000)
            assert page.locator("#previewImage").is_visible()
            browser.close()

        assert Screenshot.objects.filter(user=user).count() == 1
    finally:
        local_mgr.close_all_for_user(user.id)


def test_chrome_extension_mode_b_manual_content_script_and_stitch_math_in_chromium():
    """
    Verify Chrome Extension MV3 content.js Mode B manual scroll listener + nested container
    detection + HUD controls AND utils/stitcher_math.js manual overlap/gap stitching in Chromium.
    """
    content_css = (BASE_DIR / "chrome_extension" / "content.css").read_text(encoding="utf-8")
    content_js = (BASE_DIR / "chrome_extension" / "content.js").read_text(encoding="utf-8")
    math_js = (BASE_DIR / "chrome_extension" / "utils" / "stitcher_math.js").read_text(encoding="utf-8")

    # Strip ES export keyword for inline execution in Playwright sandbox
    inline_math_js = re.sub(r"\bexport\s+function\s+", "function ", math_js)

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 1200, "height": 700})
        page.set_content(
            """
            <!doctype html>
            <html>
            <head><style>
              body { margin: 0; height: 760px; background: #0f172a; }
              #nestedApps { height: 600px; overflow-y: auto; border: 1px solid #334155; }
              .row { height: 220px; border-bottom: 1px solid #1e293b; color: #f8fafc; padding: 16px; }
            </style></head>
            <body>
              <div id="nestedApps">
                """
            + "".join(f'<div class="row">App Row {i}</div>' for i in range(1, 20))
            + """
              </div>
            </body>
            </html>
            """
        )
        page.add_style_tag(content=content_css)
        page.add_script_tag(
            content="""
            window.__sfMsgs = [];
            window.__sfListeners = [];
            window.chrome = {
              runtime: {
                onMessage: { addListener(fn) { window.__sfListeners.push(fn); } },
                sendMessage(payload) { window.__sfMsgs.push(payload); return Promise.resolve({ ok: true }); }
              }
            };
            """
        )
        page.add_script_tag(content=content_js)
        page.add_script_tag(content=inline_math_js)

        # Start Mode B manual capture on page containing nested scroller despite small body overflow
        init_res = page.evaluate(
            """() => new Promise((resolve) => {
                window.__sfListeners[0]({ type: "START_MANUAL_CAPTURE", scrollToTop: true }, {}, resolve);
            })"""
        )
        assert init_res["ok"] is True
        assert init_res["metrics"]["mode"] == "element"
        assert "nestedapps" in init_res["metrics"]["containerLabel"].lower()
        assert page.locator("#snapforge-ext-hud.sf-manual-hud").is_visible()

        # Verify manual HUD buttons
        for cls in [".sf-btn-capture", ".sf-btn-pause", ".sf-btn-reset", ".sf-btn-finish", ".sf-btn-cancel"]:
            assert page.locator(f"#snapforge-ext-hud {cls}").is_visible()

        # Simulate user dragging nested scrollbar down to bottom
        page.evaluate(
            """() => {
                const el = document.getElementById('nestedApps');
                el.scrollTop = el.scrollHeight - el.clientHeight;
            }"""
        )
        page.wait_for_function(
            "() => window.__sfMsgs.some(m => m.type === 'MANUAL_SCROLL_EVENT' && m.metrics && m.metrics.isAtBottom)",
            timeout=5000,
        )

        # Verify dedupeAndSortManualTiles + computeManualDrawRegion math cleanly compacts jumps & overlaps
        math_check = page.evaluate(
            """() => {
                const raw = [
                  { scrollY: 900, tag: "jump_bottom" },
                  { scrollY: 0, tag: "top" },
                  { scrollY: 202, tag: "dup_a" },
                  { scrollY: 200, tag: "dup_latest" },
                ];
                const sorted = dedupeAndSortManualTiles(raw, 4);
                const r0 = computeManualDrawRegion({ scrollY: 0, dpr: 1, tileHeightPx: 400, prevCanvasBottomPx: 0, prevCoveredWorldPx: -1 });
                const r1 = computeManualDrawRegion({ scrollY: 200, dpr: 1, tileHeightPx: 400, prevCanvasBottomPx: r0.nextCanvasBottomPx, prevCoveredWorldPx: r0.nextCoveredWorldPx });
                const r2 = computeManualDrawRegion({ scrollY: 900, dpr: 1, tileHeightPx: 400, prevCanvasBottomPx: r1.nextCanvasBottomPx, prevCoveredWorldPx: r1.nextCoveredWorldPx });
                return { sorted, r0, r1, r2 };
            }"""
        )
        assert [x["scrollY"] for x in math_check["sorted"]] == [0, 200, 900]
        assert math_check["sorted"][1]["tag"] == "dup_latest"
        # Overlap between y=0..400 and y=200..600 -> r1 skips 200px duplicate cleanly!
        assert math_check["r1"]["srcY"] == 200
        assert math_check["r1"]["addDivider"] is False
        # Skipped jump from 600 to 900 -> r2 compacts with 4px divider instead of 300px blank white void!
        assert math_check["r2"]["addDivider"] is True
        assert math_check["r2"]["drawY"] == math_check["r1"]["nextCanvasBottomPx"] + 4

        page.evaluate(
            """() => new Promise((resolve) => {
                window.__sfListeners[0]({ type: "RESTORE_PAGE" }, {}, resolve);
            })"""
        )
        assert page.locator("#snapforge-ext-hud").count() == 0
        browser.close()
