"""
End-to-end Playwright browser tests for the complete SnapForge Studio UI
and Manifest V3 Chrome Extension validation.
"""

import json
from io import BytesIO
from pathlib import Path

import pytest
from django.conf import settings
from PIL import Image
from playwright.sync_api import expect, sync_playwright

from apps.screenshots.models import Screenshot


def test_chrome_extension_manifest_and_assets_valid():
    ext_dir = Path(settings.BASE_DIR) / "chrome_extension"
    manifest_path = ext_dir / "manifest.json"
    assert manifest_path.exists()

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["manifest_version"] == 3
    assert manifest["background"]["service_worker"] == "background.js"
    assert (ext_dir / manifest["background"]["service_worker"]).exists()
    assert (ext_dir / manifest["action"]["default_popup"]).exists()

    for size_path in manifest["icons"].values():
        assert (ext_dir / size_path).exists()

    for required in ("content.js", "content.css", "offscreen.html", "offscreen.js", "popup.js", "popup.css", "utils/api_client.js", "utils/stitcher_math.js"):
        assert (ext_dir / required).exists()


def test_chrome_extension_stitcher_math_and_popup_in_chromium():
    ext_dir = Path(settings.BASE_DIR) / "chrome_extension"
    stitch_js = (ext_dir / "utils" / "stitcher_math.js").read_text(encoding="utf-8")
    # Convert ES module export to global test evaluation
    plain_js = stitch_js.replace("export function ", "function ")

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page()
        page.set_content(f"<script>{plain_js}</script>")

        next_y = page.evaluate("computeNextScrollY(0, 800, 3000, 30000, 0.1)")
        assert next_y == 720

        r0 = page.evaluate("computeTileDrawRegion({ scrollY: 0, dpr: 1, tileHeightPx: 800, prevBottomPx: 0, maxCanvasHeight: 5000 })")
        assert r0["drawY"] == 0 and r0["drawHeight"] == 800

        r1 = page.evaluate("computeTileDrawRegion({ scrollY: 720, dpr: 1, tileHeightPx: 800, prevBottomPx: 800, maxCanvasHeight: 5000 })")
        assert r1["srcY"] == 80 and r1["drawY"] == 800 and r1["drawHeight"] == 720 and r1["nextBottomPx"] == 1520

        browser.close()


def test_chrome_extension_content_script_and_area_overlay_in_chromium():
    ext_dir = Path(settings.BASE_DIR) / "chrome_extension"
    content_css = (ext_dir / "content.css").read_text(encoding="utf-8")
    content_js = (ext_dir / "content.js").read_text(encoding="utf-8")

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 1000, "height": 700})
        page.set_content(f"""
        <!DOCTYPE html>
        <html>
          <head><style>{content_css}
            body {{ margin: 0; height: 2600px; }}
            #hdr {{ position: fixed; top: 0; left: 0; right: 0; height: 50px; background: #111; color: #fff; }}
          </style></head>
          <body>
            <header id="hdr">Fixed Bar</header>
            <main style="padding-top: 60px;">Extension Test Content</main>
          </body>
        </html>
        """)

        # Shim chrome.runtime messaging so content.js registers its listener cleanly
        page.evaluate("""
        window.__sfListeners = [];
        window.chrome = {
          runtime: {
            onMessage: { addListener: (fn) => window.__sfListeners.push(fn) },
            sendMessage: async () => ({ ok: true })
          }
        };
        """)
        page.add_script_tag(content=content_js)

        def call_content(msg):
            return page.evaluate(
                """(m) => new Promise((resolve) => {
                    window.__sfListeners[0](m, {}, resolve);
                })""",
                msg,
            )

        prep = call_content({"type": "PREPARE_CAPTURE"})
        assert prep["ok"] is True
        assert prep["metrics"]["scrollHeight"] >= 2600

        call_content({"type": "FREEZE_STICKY"})
        assert page.evaluate("getComputedStyle(document.getElementById('hdr')).visibility") == "hidden"

        scrolled = call_content({"type": "SCROLL_TO", "y": 600})
        assert scrolled["metrics"]["scrollY"] == 600

        # Test interactive in-page Area Selection overlay
        page.evaluate("""() => {
            window.__areaPromise = new Promise((resolve) => {
                window.__sfListeners[0]({ type: 'START_AREA_SELECTION' }, {}, resolve);
            });
        }""")
        page.wait_for_selector("#snapforge-area-overlay")
        page.mouse.move(100, 100)
        page.mouse.down()
        page.mouse.move(320, 260)
        page.mouse.up()
        assert "220 × 160" in page.inner_text("#snapforge-area-dims")
        page.click("#snapforge-area-confirm")
        sel_result = page.evaluate("window.__areaPromise")
        assert sel_result["cancelled"] is False
        assert sel_result["rect"]["width"] == 220 and sel_result["rect"]["height"] == 160

        call_content({"type": "RESTORE_PAGE"})
        assert page.evaluate("getComputedStyle(document.getElementById('hdr')).visibility") == "visible"

        browser.close()


@pytest.mark.django_db(transaction=True)
def test_e2e_dashboard_all_modes_editor_exports_clipboard_history(live_server, tmp_path):
    # Create a real local PNG file to test Mode 3 local selection
    sample_img = Image.new("RGB", (600, 400), (99, 102, 241))
    sample_file = tmp_path / "sample-upload.png"
    sample_img.save(sample_file, format="PNG")

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(
            viewport={"width": 1400, "height": 900},
            accept_downloads=True,
        )
        # Grant clipboard permissions so real ClipboardItem copy succeeds in Chromium
        context.grant_permissions(["clipboard-read", "clipboard-write"], origin=live_server.url)

        # Mock getDisplayMedia with a genuine Canvas CaptureStream MediaStream
        # that dynamically draws scrolled rows when window.__scrollDemoOffset changes
        context.add_init_script("""
        (() => {
            window.__scrollDemoOffset = 0;
            if (!navigator.mediaDevices) {
                Object.defineProperty(navigator, 'mediaDevices', { value: {} });
            }
            navigator.mediaDevices.getDisplayMedia = async () => {
                const c = document.createElement('canvas');
                c.width = 640;
                c.height = 360;
                const ctx = c.getContext('2d');
                const drawFrame = () => {
                    ctx.fillStyle = '#0f172a';
                    ctx.fillRect(0, 0, 640, 360);
                    // Fixed top header
                    ctx.fillStyle = '#1e293b';
                    ctx.fillRect(0, 0, 640, 70);
                    ctx.fillStyle = '#f8fafc';
                    ctx.font = 'bold 20px sans-serif';
                    ctx.fillText('Installed Apps (112)', 20, 42);
                    // Scrolled rows
                    for (let i = 0; i < 20; i++) {
                        const ry = 85 + i * 65 - window.__scrollDemoOffset;
                        if (ry > 5 && ry < 360) {
                            ctx.fillStyle = i % 2 === 0 ? '#334155' : '#273449';
                            ctx.fillRect(40, ry, 540, 52);
                            ctx.fillStyle = '#38bdf8';
                            ctx.fillText('App Item #' + (i + 1), 60, ry + 32);
                        }
                    }
                };
                drawFrame();
                const iv = setInterval(drawFrame, 60);
                const stream = c.captureStream(20);
                const origStop = stream.getTracks()[0].stop.bind(stream.getTracks()[0]);
                stream.getTracks()[0].stop = () => { clearInterval(iv); origStop(); };
                window.__lastMockStream = stream;
                return stream;
            };
        })();
        """)

        page = context.new_page()
        page_errors = []
        page.on("pageerror", lambda err: page_errors.append(str(err)))

        # 1. Register a real user via UI
        page.goto(f"{live_server.url}/accounts/register/")
        page.fill('input[name="username"]', "e2e_user")
        page.fill('input[name="email"]', "e2e@example.com")
        page.fill('input[name="password1"]', "StrongPass123!")
        page.fill('input[name="password2"]', "StrongPass123!")
        page.click('button[type="submit"]')
        page.wait_for_url(f"{live_server.url}/")

        assert "SnapForge Studio" in page.title()

        # 1b. Mode 1: Full Webpage Capture via Dashboard UI -> Background ThreadPool -> Live Polling -> Preview
        page.fill("#urlInput", "https://example.com")
        page.click("#btnStartUrlCapture")
        page.wait_for_selector("#captureProgressPanel:not(.hidden)")
        page.locator(".toast.success", has_text="Full webpage screenshot captured").wait_for(timeout=30000)
        page.wait_for_selector("#previewActiveWrap:not(.hidden)")
        assert "1440 ×" in page.inner_text("#previewDimsChip")

        # 2. Mode 2: Computer Screen Capture -> stops tracks -> saves & previews
        page.click("#btnScreenCapture")
        page.locator(".toast.success", has_text="Computer screen captured").wait_for(timeout=8000)
        page.wait_for_selector("#previewActiveWrap:not(.hidden)")
        assert "640 × 360 px" in page.inner_text("#previewDimsChip")
        tracks_ended = page.evaluate(
            "window.__lastMockStream.getTracks().every(t => t.readyState === 'ended')"
        )
        assert tracks_ended is True

        # 2b. Mode 2 Scrolling Window Capture -> simulated scrolling -> Finish & Stitch -> taller output
        page.click("#btnScrollingWindowCapture")
        page.wait_for_selector("#scrollSessionPanel:not(.hidden)")
        expect(page.locator("#scrollSessCount")).to_have_text("1", timeout=5000)
        page.evaluate("window.__scrollDemoOffset = 140;")
        expect(page.locator("#scrollSessCount")).to_have_text("2", timeout=5000)
        page.evaluate("window.__scrollDemoOffset = 280;")
        expect(page.locator("#scrollSessCount")).to_have_text("3", timeout=5000)
        page.click("#btnScrollFinish")
        page.wait_for_selector("#scrollSessionPanel", state="hidden")
        page.locator(".toast.success", has_text="Stitched").wait_for(timeout=10000)
        dims_after_scroll = page.inner_text("#previewDimsChip")
        # Must be taller than a single 360px frame!
        stitched_h = int(dims_after_scroll.split("×")[1].replace("px", "").strip())
        assert stitched_h >= 600, f"Expected >= 600px, got {dims_after_scroll}"

        # 3. Preview Zoom controls
        page.click("#btnZoom100")
        assert page.inner_text("#zoomReadout") == "100%"
        page.click("#btnZoomIn")
        assert page.inner_text("#zoomReadout") == "125%"
        page.click("#btnZoomFit")
        assert page.inner_text("#zoomReadout") == "Fit"

        # 4. Copy Screenshot to Clipboard (real ClipboardItem API)
        page.click("#btnCopyScreenshot")
        copy_toast = page.locator(".toast.success", has_text="copied to clipboard")
        copy_toast.wait_for(timeout=5000)
        assert "copied to clipboard" in copy_toast.inner_text().lower()

        # 5. Download PNG, JPG, PDF, and Readable Grid / ZIP exports
        for fmt_val, expected_ext in [
            ("PNG", ".png"),
            ("PNG_GRID", ".png"),
            ("JPG", ".jpg"),
            ("PDF_CONTINUOUS", ".pdf"),
            ("ZIP_PAGES", ".zip"),
        ]:
            page.select_option("#exportFormatSelect", fmt_val)
            with page.expect_download() as dl_info:
                page.click("#btnDownloadScreenshot")
            dl = dl_info.value
            assert dl.suggested_filename.endswith(expected_ext)
            dl_path = dl.path()
            assert Path(dl_path).stat().st_size > 200

        # 6. Mode 3: Selected Area Screenshot via local image + drag selection + Confirm
        page.set_input_files("#areaLocalFileInput", str(sample_file))
        page.wait_for_selector("#areaSelectorModal:not(.hidden)")
        canvas_box = page.locator("#areaBackdropCanvas").bounding_box()
        assert canvas_box is not None

        page.mouse.move(canvas_box["x"] + 50, canvas_box["y"] + 40)
        page.mouse.down()
        page.mouse.move(canvas_box["x"] + 250, canvas_box["y"] + 200)
        page.mouse.up()

        assert not page.is_disabled("#btnAreaConfirm")
        assert "×" in page.inner_text("#areaDimsBadge")
        page.click("#btnAreaConfirm")
        page.wait_for_selector("#areaSelectorModal", state="hidden")
        page.locator(".toast.success", has_text="Selected area").wait_for(timeout=5000)
        assert page.inner_text("#historyCountBadge") == "4"

        # 6b. Mode 3: Selected Area on Current Workspace & Selected Area on Website URL
        page.click("#btnAreaCurrentPage")
        page.wait_for_selector("#areaSelectorModal:not(.hidden)", timeout=10000)
        ws_box = page.locator("#areaBackdropCanvas").bounding_box()
        page.mouse.move(ws_box["x"] + 30, ws_box["y"] + 30)
        page.mouse.down()
        page.mouse.move(ws_box["x"] + 210, ws_box["y"] + 170)
        page.mouse.up()
        page.click("#btnAreaConfirm")
        page.wait_for_selector("#areaSelectorModal", state="hidden")
        expect(page.locator("#historyCountBadge")).to_have_text("5", timeout=8000)

        page.fill("#areaUrlInput", "https://example.com")
        page.click("#btnAreaFromUrl")
        page.wait_for_selector("#areaSelectorModal:not(.hidden)", timeout=20000)
        url_box = page.locator("#areaBackdropCanvas").bounding_box()
        page.mouse.move(url_box["x"] + 40, url_box["y"] + 40)
        page.mouse.down()
        page.mouse.move(url_box["x"] + 240, url_box["y"] + 190)
        page.mouse.up()
        page.click("#btnAreaConfirm")
        page.wait_for_selector("#areaSelectorModal", state="hidden")
        expect(page.locator("#historyCountBadge")).to_have_text("6", timeout=8000)

        # 7. Built-in Screenshot Editor: Draw Rect -> Blur -> Rotate -> Undo -> Save as Copy
        page.click("#btnOpenEditor")
        page.wait_for_selector("#editorModal:not(.hidden)")
        ed_box = page.locator("#editorCanvas").bounding_box()
        assert ed_box is not None

        page.click('.tool-btn[data-tool="rect"]')
        page.mouse.move(ed_box["x"] + 20, ed_box["y"] + 20)
        page.mouse.down()
        page.mouse.move(ed_box["x"] + 80, ed_box["y"] + 80)
        page.mouse.up()

        page.click("#btnEdRotateRight")
        page.click("#btnEdUndo")
        page.fill("#edSaveFilename", "e2e-edited-copy")
        page.click("#btnEdSaveCopy")
        page.wait_for_selector("#editorModal", state="hidden")
        page.locator(".toast.success", has_text="Saved as new edited screenshot").wait_for(timeout=5000)
        assert page.inner_text("#historyCountBadge") == "7"

        # 8. History Search, Compare, Extension & Settings + Theme Toggle
        page.click('.nav-item[data-section="history"]')
        page.wait_for_selector("#section-history:not(.hidden)")
        expect(page.locator(".history-card")).to_have_count(7, timeout=5000)

        page.fill("#historySearchInput", "edited")
        expect(page.locator(".history-card")).to_have_count(1, timeout=5000)

        page.click('.nav-item[data-section="compare"]')
        page.wait_for_selector("#section-compare:not(.hidden)")
        page.click('[data-compare-mode="slider"]')
        assert not page.locator("#compareSliderView").is_hidden()

        page.click('.nav-item[data-section="extension"]')
        page.wait_for_selector("#section-extension:not(.hidden)")
        assert len(page.input_value("#extTokenInput")) >= 20

        page.click("#btnThemeToggle")
        assert page.get_attribute("html", "data-theme") == "light"

        page.click('.nav-item[data-section="settings"]')
        page.wait_for_selector("#section-settings:not(.hidden)")
        page.select_option("#setFormat", "JPG")
        page.click('#settingsForm button[type="submit"]')
        page.wait_for_timeout(300)

        assert page_errors == []
        browser.close()

    # Verify persisted DB state outside sync_playwright's asyncio context
    assert Screenshot.objects.filter(capture_type="computer_screen").count() == 2
    assert Screenshot.objects.filter(capture_type="selected_area").count() == 3
    assert Screenshot.objects.filter(capture_type="edited").count() == 1


@pytest.mark.django_db(transaction=True)
def test_e2e_ultra_tall_copy_pages_studio_and_clipboard(live_server):
    from django.contrib.auth.models import User
    from PIL import ImageDraw
    from apps.screenshots.services import save_screenshot_from_bytes

    user = User.objects.create_user(username="tall_copy_user", password="StrongPass123!")
    tall_img = Image.new("RGB", (800, 3600), (24, 24, 30))
    draw = ImageDraw.Draw(tall_img)
    for y in range(40, 3550, 120):
        draw.rectangle([30, y, 770, y + 80], fill=(45, 50, 62))
        draw.rectangle([50, y + 20, 320, y + 48], fill=(220, 230, 245))
    buf = BytesIO()
    tall_img.save(buf, format="PNG")
    ss = save_screenshot_from_bytes(
        user=user,
        raw_bytes=buf.getvalue(),
        filename="tall-apps-list",
        image_format="PNG",
        capture_type="computer_screen",
    )

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(viewport={"width": 1366, "height": 820})
        context.grant_permissions(["clipboard-read", "clipboard-write"], origin=live_server.url)
        page = context.new_page()
        page_errors = []
        page.on("pageerror", lambda err: page_errors.append(str(err)))

        page.goto(f"{live_server.url}/accounts/login/")
        page.fill('input[name="username"]', "tall_copy_user")
        page.fill('input[name="password"]', "StrongPass123!")
        page.click('button[type="submit"]')
        page.wait_for_url(f"{live_server.url}/")

        page.wait_for_selector("#previewActiveWrap:not(.hidden)", timeout=8000)
        expect(page.locator("#tallReadableBanner")).to_be_visible()
        expect(page.locator("#btnCopyAllTogether")).to_be_visible()
        expect(page.locator("#btnOpenCopyPages")).to_be_visible()

        # Verify 1-click "Copy All Together" copies complete combined screenshot cleanly
        page.click("#btnCopyAllTogether")
        page.locator(".toast.success", has_text="Copied COMPLETE screenshot").wait_for(timeout=8000)

        # Clicking Copy Screenshot on an ultra-tall 800x3600 screenshot copies crisp Sheet 1 (<=1920px wide)
        # AND opens the Copy Readable Pages Studio modal!
        page.click("#btnCopyScreenshot")
        page.wait_for_selector("#copyPagesModal:not(.hidden)", timeout=8000)
        page.locator(".toast.success", has_text="Copied Sheet 1").wait_for(timeout=8000)

        expect(page.locator("#copyPagesList .card")).to_have_count(3, timeout=8000)
        expect(page.locator("#copyPagesProgressChip")).to_have_text("1 / 3 Copied", timeout=5000)

        # Verify Sheet 1 stays <= 1920px wide and <= 900px tall (zero ChatGPT downscale blur!)
        s1_dims = page.evaluate("""() => {
            const im = document.querySelector('#copyPageCard-sheets-1 img');
            return { w: im.naturalWidth, h: im.naturalHeight, clientW: im.clientWidth };
        }""")
        assert s1_dims["w"] <= 1920
        assert s1_dims["h"] <= 900
        assert s1_dims["clientW"] >= 600

        # Click "Copy Next ->" copies Sheet 2 cleanly
        page.click("#btnCopyNextPage")
        expect(page.locator("#copyPagesProgressChip")).to_have_text("2 / 3 Copied", timeout=8000)
        page.locator(".toast.success", has_text="Copied Sheet 2").wait_for(timeout=8000)

        # Switch to 1-Column 100% Exact Pages mode and verify exact width/height
        page.click("#btnCopyModePages")
        expect(page.locator("#copyPagesList .card")).to_have_count(6, timeout=8000)
        page.wait_for_function("""() => {
            const im = document.querySelector('#copyPageCard-pages-1 img');
            return Boolean(im && im.complete && im.naturalWidth > 0);
        }""")
        p1_dims = page.evaluate("""() => {
            const im = document.querySelector('#copyPageCard-pages-1 img');
            return { w: im.naturalWidth, h: im.naturalHeight };
        }""")
        assert p1_dims["w"] == 800
        # Boundary-aware splitting cuts cleanly in the gutter above the next card (~620px + 36px header)
        assert 500 <= p1_dims["h"] <= 800

        # Also test Reader Visible View crop copy
        page.click("#btnCopyPagesClose")
        page.wait_for_selector("#copyPagesModal", state="hidden")
        page.click("#btnOpenFullReader")
        page.wait_for_selector("#fullReaderModal:not(.hidden)")
        page.wait_for_function("document.getElementById('readerImage').complete && document.getElementById('readerImage').naturalHeight > 3000")
        page.click("#btnReaderCopyView")
        page.locator(".toast.success", has_text="Visible Reader View").wait_for(timeout=8000)

        assert ss.id  # ensure unused warning doesn't arise
        assert page_errors == []
        browser.close()
