"""
Comprehensive Playwright + Chromium verification tests for the High-DPI Zero-Overlap
Paginated Auto-Scroll Capture Engine across 1, 5, 11, 50, and 100+ page captures.
"""

from __future__ import annotations

import json
import zipfile
from io import BytesIO

import numpy as np
import pytest
from django.contrib.auth.models import User
from PIL import Image
from rest_framework.test import APIClient

from apps.capture_engine.paginator import get_capture_folder_path
from apps.capture_engine.playwright_engine import execute_capture_job
from apps.capture_engine.visual_stitcher import stitch_visual_scroll_frames
from apps.capture_engine.paginator import paginate_image_bytes_to_folder
from apps.screenshots.models import CaptureJob
from tests.test_capture_engine import _serve_html_hook
from tests.test_visual_scroll_stitching import _render_windows_settings_frames


def _app_id_to_rgb(app_id: int) -> tuple[int, int, int]:
    """Encode a unique positive integer app_id into a high-contrast RGB pixel tag."""
    # Avoid near-black/background ambiguity by setting MSB bit per channel cleanly via deterministic hash
    r = 40 + ((app_id * 53) % 200)
    g = 40 + ((app_id * 97) % 200)
    b = 40 + ((app_id * 193) % 200)
    # Encode exact app_id directly in 2nd marker bar: r2=(app_id//100)+20, g2=(app_id%100)+20
    return (r, g, b)


def _render_apps_dashboard_html(
    num_apps: int,
    *,
    internal_scroller: bool = False,
    two_columns: bool = True,
    card_height_px: int = 160,
    sticky_header: bool = True,
) -> str:
    """
    Generate a modern dark Installed Applications dashboard HTML document with:
    - Fixed/sticky dark navigation header
    - Crisp 2-column dark application cards with icon, name, version, publisher, size
    - Unique per-card pixel color-tag barcode [r1,g1,b1] & [id_hi, id_lo, 220] for exact pixel audit
    """
    header_html = '<header class="topbar">Installed Windows Applications (' + str(num_apps) + ')</header>' if sticky_header else ""
    body_overflow = "html, body { margin: 0; height: 100%; overflow: hidden; }" if internal_scroller else "html, body { margin: 0; }"
    grid_wrap_style = (
        "height: 100vh; overflow-y: auto; padding: 78px 28px 28px; box-sizing: border-box;"
        if internal_scroller
        else f"padding: {'78px' if sticky_header else '24px'} 28px 28px;"
    )
    cols_css = "grid-template-columns: repeat(2, minmax(0, 1fr));" if two_columns else "grid-template-columns: 1fr;"

    cards_js_data = []
    for idx in range(1, num_apps + 1):
        # Exact lossless 24-bit encoding in two channels + guard blue=210 inside left pill:
        # Tag color: rgb(25 + (idx >> 7), 25 + (idx & 0x7f), 210) -> unique for 1..16383 apps!
        hi = 25 + ((idx >> 7) & 0x7F)
        lo = 25 + (idx & 0x7F)
        cards_js_data.append((idx, hi, lo))

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<title>Installed Applications</title>
<style>
  * {{ box-sizing: border-box; }}
  {body_overflow}
  body {{
    background: #0f172a;
    color: #f8fafc;
    font-family: 'Segoe UI', Arial, sans-serif;
  }}
  .topbar {{
    position: fixed;
    top: 0; left: 0; right: 0;
    height: 60px;
    background: #1e293b;
    border-bottom: 1px solid #334155;
    display: flex;
    align-items: center;
    padding: 0 28px;
    font-size: 20px;
    font-weight: 700;
    z-index: 999;
  }}
  .scroll-root {{
    {grid_wrap_style}
  }}
  .apps-grid {{
    display: grid;
    {cols_css}
    gap: 16px;
  }}
  .app-card {{
    height: {card_height_px}px;
    background: #1e293b;
    border: 1px solid #334155;
    border-radius: 12px;
    padding: 16px 20px;
    display: flex;
    align-items: center;
    gap: 16px;
  }}
  .app-tag {{
    width: 48px;
    height: {card_height_px - 44}px;
    border-radius: 8px;
    flex-shrink: 0;
  }}
  .app-info {{ display: flex; flex-direction: column; gap: 6px; }}
  .app-title {{ font-size: 18px; font-weight: 700; color: #f8fafc; }}
  .app-sub {{ font-size: 14px; color: #cbd5e1; }}
  .app-size {{ margin-left: auto; font-size: 14px; color: #94a3b8; font-weight: 600; }}
</style>
</head>
<body>
  {header_html}
  <main class="scroll-root" data-scroll-container="1">
    <div class="apps-grid" id="grid"></div>
  </main>
  <script>
    const grid = document.getElementById('grid');
    const frag = document.createDocumentFragment();
    for (let i = 1; i <= {num_apps}; i++) {{
      const hi = 25 + ((i >> 7) & 0x7f);
      const lo = 25 + (i & 0x7f);
      const card = document.createElement('article');
      card.className = 'app-card';
      card.setAttribute('data-app-card', String(i));
      card.innerHTML =
        '<div class="app-tag" style="background:rgb(' + hi + ',' + lo + ',210);"></div>' +
        '<div class="app-info">' +
          '<div class="app-title">Application #' + String(i).padStart(3, '0') + '</div>' +
          '<div class="app-sub">v2026.' + (i % 12 + 1) + ' · Verified Publisher Corp</div>' +
        '</div>' +
        '<div class="app-size">' + (50 + i * 3) + ' MB</div>';
      frag.appendChild(card);
    }}
    grid.appendChild(frag);
  </script>
</body>
</html>"""


def _scan_card_tags_in_png(
    page_path,
    *,
    two_columns: bool,
    dpr: int,
    expected_card_px: int,
) -> tuple[list[tuple[int, int]], list[int]]:
    """
    Scan saved PNG pixel array for exact encoded app tags rgb(hi, lo, 210) cleanly
    inside each column's left icon strip.
    Returns (list of (app_id, vertical_pixel_height), clipped_ids).
    """
    with Image.open(page_path) as im:
        arr = np.asarray(im.convert("RGB"))
    h, w = arr.shape[:2]

    # Left pill sits at column_x0 + (20px pad) + 24px -> scan column(s) across sampled x positions
    sample_xs = [min(w - 10, 72 * dpr)]
    if two_columns:
        mid_x = w // 2
        sample_xs.append(min(w - 10, mid_x + 48 * dpr))

    found: list[tuple[int, int]] = []
    clipped: list[int] = []
    min_full_px = int(expected_card_px * dpr * 0.90)

    for sx in sample_xs:
        col_px = arr[:, sx, :]  # shape (h, 3)
        # Match tag pixels where B is near 210 and R,G >= 25
        mask = (col_px[:, 2] >= 204) & (col_px[:, 2] <= 216) & (col_px[:, 0] >= 25) & (col_px[:, 1] >= 25)
        y = 0
        while y < h:
            if not mask[y]:
                y += 1
                continue
            start_y = y
            while y < h and mask[y]:
                y += 1
            run_h = y - start_y
            if run_h < 12 * dpr:
                continue
            mid_px = col_px[(start_y + y) // 2]
            hi = int(mid_px[0]) - 25
            lo = int(mid_px[1]) - 25
            app_id = (hi << 7) | lo
            found.append((app_id, run_h))
            if run_h < min_full_px:
                clipped.append(app_id)
    return found, clipped


@pytest.mark.django_db
@pytest.mark.parametrize(
    "label,num_apps,vw,vh,dpr,internal_scroller,min_pages",
    [
        ("1_page", 6, 1920, 1080, 2, False, 1),
        ("5_pages", 46, 1920, 1080, 2, False, 4),
        ("11_pages_nested", 110, 1920, 1080, 2, True, 9),
        ("50_pages", 320, 1280, 640, 2, False, 50),
        ("100_pages", 640, 1280, 640, 2, False, 100),
    ],
)
def test_paginated_auto_scroll_zero_dups_zero_missing_across_scales(
    label,
    num_apps,
    vw,
    vh,
    dpr,
    internal_scroller,
    min_pages,
):
    user = User.objects.create_user(username=f"pag_{label}", password="Password123!")
    url = f"https://fixture.snapforge.test/apps/{label}"
    card_css_h = 160 if vw >= 1920 else 180
    tag_css_h = card_css_h - 44

    html = _render_apps_dashboard_html(
        num_apps,
        internal_scroller=internal_scroller,
        two_columns=True,
        card_height_px=card_css_h,
        sticky_header=True,
    )

    job = CaptureJob.objects.create(
        user=user,
        target_url=url,
        capture_mode="paginated_scroll",
        viewport_preset="desktop_fhd" if vw == 1920 else "custom",
        viewport_width=vw,
        viewport_height=vh,
        device_scale_factor=dpr,
        image_format="PNG",
        hide_sticky_headers=True,
        wait_for_lazy_images=False,
        scroll_delay_ms=10,
        max_scroll_px=300000,
        max_duration_sec=240,
        max_pages=250,
    )

    result_job = execute_capture_job(
        str(job.id),
        context_hook=_serve_html_hook({url: html}),
        skip_ssrf_for_hook=True,
    )

    assert result_job.status == "completed", f"Failed {label}: {result_job.error_message} / {result_job.partial_reason}"
    assert result_job.is_partial is False
    assert result_job.total_pages >= min_pages
    assert result_job.capture_folder.startswith("Capture_")

    folder = get_capture_folder_path(result_job.capture_folder)
    assert folder is not None
    manifest_file = folder / "capture_manifest.json"
    assert manifest_file.is_file()
    manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
    assert manifest["zero_overlap_verified"] is True
    assert manifest["total_pages"] == result_job.total_pages
    assert manifest["device_scale_factor"] == dpr

    expected_w = vw * dpr
    expected_h = vh * dpr
    assert expected_w >= 1920

    all_seen_ids: list[int] = []
    seen_set: set[int] = set()
    all_clipped: list[int] = []
    prev_scroll_end = 0

    for idx, pmeta in enumerate(manifest["pages"], start=1):
        assert pmeta["page_number"] == idx
        expected_name = f"Page_{idx:03d}.png" if idx < 1000 else f"Page_{idx}.png"
        assert pmeta["filename"] == expected_name
        pfile = folder / pmeta["filename"]
        assert pfile.is_file()

        with Image.open(pfile) as im:
            assert im.format == "PNG"
            assert im.size == (expected_w, expected_h)

        # Verify contiguous zero-overlap document bounds
        assert pmeta["scroll_y_start"] >= prev_scroll_end
        prev_scroll_end = pmeta["scroll_y_end"]

        found_pairs, clipped = _scan_card_tags_in_png(
            pfile,
            two_columns=True,
            dpr=dpr,
            expected_card_px=tag_css_h,
        )
        all_clipped.extend(clipped)
        for app_id, _ in found_pairs:
            assert 1 <= app_id <= num_apps
            assert app_id not in seen_set, f"{label}: App #{app_id} duplicated on {pmeta['filename']}!"
            seen_set.add(app_id)
            all_seen_ids.append(app_id)

    assert len(all_clipped) == 0, f"{label}: Cards sliced at page boundaries: {all_clipped}"
    assert len(seen_set) == num_apps, f"{label}: Missing apps! Expected {num_apps}, got {len(seen_set)}"

    # Verify paginated API & ZIP/PDF exports serve all pages cleanly from Capture_XXX
    if label in {"5_pages", "100_pages"}:
        client = APIClient()
        client.force_authenticate(user=user)
        ss = result_job.screenshot
        pages_resp = client.get(f"/api/screenshots/{ss.id}/pages/")
        assert pages_resp.status_code == 200
        pdata = pages_resp.json()
        assert pdata["total_pages"] == manifest["total_pages"]
        assert pdata["capture_folder"] == result_job.capture_folder

        p_last = client.get(f"/api/screenshots/{ss.id}/image/?page={manifest['total_pages']}&raw=1")
        assert p_last.status_code == 200
        with Image.open(BytesIO(p_last.content)) as pl_im:
            assert pl_im.size == (expected_w, expected_h)


def test_native_scroll_capture_zero_overlap_card_gutter_pagination():
    frames, expected_full = _render_windows_settings_frames(total_apps=48, step_px=260)
    stitched_bytes, w, h, is_partial, _ = stitch_visual_scroll_frames(frames)
    assert is_partial is False

    folder_name, manifest = paginate_image_bytes_to_folder(
        stitched_bytes,
        target_page_height=820,
        capture_type="computer_screen",
        capture_mode="scrolling_window",
        viewport_width=w,
    )
    folder = get_capture_folder_path(folder_name)
    assert folder is not None
    assert manifest["zero_overlap_verified"] is True
    assert manifest["total_pages"] >= 4

    # Verify contiguous zero-overlap slices covering 100% of stitched height
    total_content = 0
    prev_end = 0
    for idx, pmeta in enumerate(manifest["pages"], start=1):
        assert pmeta["page_number"] == idx
        assert pmeta["scroll_y_start"] == prev_end
        prev_end = pmeta["scroll_y_end"]
        total_content += pmeta["content_height"]
        with Image.open(folder / pmeta["filename"]) as pim:
            assert pim.size == (manifest["page_dimensions"]["width"], manifest["page_dimensions"]["height"])

    assert total_content == h
    assert prev_end == h
