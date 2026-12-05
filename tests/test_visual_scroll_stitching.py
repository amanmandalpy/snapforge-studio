"""Tests for the visual scrolling window/screen stitcher (fixed headers + sidebars)."""

from io import BytesIO

import numpy as np
import pytest
from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from PIL import Image, ImageDraw
from rest_framework.test import APIClient

from apps.capture_engine.visual_stitcher import stitch_visual_scroll_frames


def _render_windows_settings_frames(
    *,
    win_w: int = 1000,
    win_h: int = 640,
    sidebar_w: int = 220,
    header_h: int = 140,
    total_apps: int = 40,
    row_h: int = 64,
    step_px: int = 280,
) -> tuple[list[bytes], np.ndarray]:
    """
    Simulate a native Windows Settings 'Installed apps' window with:
    - Fixed left sidebar (x=0..220)
    - Fixed top header (y=0..140)
    - Scrollable app list of `total_apps` unique colored cards
    """
    list_h = total_apps * row_h
    list_w = win_w - sidebar_w
    full_list = Image.new("RGB", (list_w, list_h), (24, 24, 27))
    ldraw = ImageDraw.Draw(full_list)
    for idx in range(total_apps):
        y0 = idx * row_h + 6
        y1 = (idx + 1) * row_h - 6
        color = ((idx * 37) % 180 + 50, (idx * 73) % 180 + 50, (idx * 113) % 180 + 50)
        ldraw.rectangle([24, y0, list_w - 36, y1], fill=(39, 39, 42), outline=color, width=2)
        ldraw.rectangle([40, y0 + 12, 76, y1 - 12], fill=color)
        # Distinct horizontal bar pattern encoding row index (non-repeating)
        bar_w = 80 + ((idx * 37) % 290)
        ldraw.rectangle([96, y0 + 18, 96 + bar_w, y0 + 30], fill=(228, 228, 231))

    scroll_view_h = win_h - header_h
    max_scroll = max(0, list_h - scroll_view_h)

    offsets = list(range(0, max_scroll, step_px))
    if not offsets or offsets[-1] != max_scroll:
        offsets.append(max_scroll)

    frames: list[bytes] = []
    for off in offsets:
        frame = Image.new("RGB", (win_w, win_h), (32, 32, 36))
        # Fixed sidebar
        fdraw = ImageDraw.Draw(frame)
        fdraw.rectangle([0, 0, sidebar_w - 1, win_h], fill=(28, 28, 32))
        for s in range(6):
            fdraw.rectangle([24, 80 + s * 46, 170, 108 + s * 46], fill=(55, 55, 65))
        # Fixed top header
        fdraw.rectangle([sidebar_w, 0, win_w, header_h - 1], fill=(32, 32, 36))
        fdraw.rectangle([sidebar_w + 24, 34, sidebar_w + 300, 62], fill=(244, 244, 245))
        fdraw.rectangle([sidebar_w + 24, 82, sidebar_w + 460, 114], fill=(63, 63, 70))

        # Paste scrolled slice of full_list
        crop = full_list.crop((0, off, list_w, off + scroll_view_h))
        frame.paste(crop, (sidebar_w, header_h))

        buf = BytesIO()
        frame.save(buf, format="PNG")
        frames.append(buf.getvalue())

    return frames, np.asarray(full_list)


def test_visual_stitcher_stitches_native_window_with_fixed_sidebar_and_header():
    frames, expected_list = _render_windows_settings_frames(total_apps=40, step_px=280)
    out_bytes, w, h, is_partial, reason = stitch_visual_scroll_frames(frames)

    assert is_partial is False, f"Unexpected partial reason: {reason}"
    assert w == 1000
    # Header (140) + full 40 apps (40 * 64 = 2560) = 2700px
    assert h == 140 + 40 * 64

    with Image.open(BytesIO(out_bytes)) as stitched:
        arr = np.asarray(stitched.convert("RGB"))

    # Verify the stitched scrollable region [140:, 220:] matches expected_list pixel-for-pixel!
    actual_list = arr[140:, 220:]
    diff = np.abs(actual_list.astype(np.int16) - expected_list.astype(np.int16))
    assert float(np.mean(diff)) == 0.0


def test_visual_stitcher_flags_scroll_gap_honestly():
    # Jump bigger than viewport height -> cannot overlap seamlessly -> must report partial/gap
    frames, _ = _render_windows_settings_frames(total_apps=30, step_px=700)
    _, _, _, is_partial, reason = stitch_visual_scroll_frames(frames)
    assert is_partial is True
    assert "overlap" in reason.lower()


def test_visual_stitcher_ignores_focus_ring_cursor_stationary_and_upward_frames():
    """
    Simulate real Windows Settings behavior seen in user captures:
    - Frame 0 has a bright focus outline on the 'Search apps' bar
    - Frame 1 is stationary (dy=0, only focus ring disappeared + mouse arrow appeared)
    - Scrolling frames move down steadily with a moving white cursor inside the list
    - One frame briefly scrolls UP (dy < 0) before continuing down
    Verifies ZERO duplicated header bars and exact final stitched height!
    """
    raw_frames, expected_list = _render_windows_settings_frames(total_apps=25, step_px=240)
    pil_frames = [Image.open(BytesIO(b)).convert("RGB") for b in raw_frames]

    # Add purple focus ring on Search apps bar ONLY in Frame 0
    f0 = pil_frames[0].copy()
    d0 = ImageDraw.Draw(f0)
    d0.rectangle([244, 82, 680, 114], outline=(168, 85, 247), width=3)

    # Frame 1: stationary copy of raw_frames[0] with a white cursor arrow at (550, 350)
    f1_stationary = pil_frames[0].copy()
    d1 = ImageDraw.Draw(f1_stationary)
    d1.polygon([(550, 350), (550, 372), (562, 366)], fill=(255, 255, 255))

    # Add moving cursor arrows onto scrolling frames + insert an upward scroll frame
    sequence = [f0, f1_stationary]
    for idx, pf in enumerate(pil_frames[1:], start=1):
        copy_f = pf.copy()
        df = ImageDraw.Draw(copy_f)
        df.polygon([(480 + idx * 12, 300), (480 + idx * 12, 320), (492 + idx * 12, 314)], fill=(255, 255, 255))
        sequence.append(copy_f)
        if idx == 2:
            # Brief upward jitter (repeat earlier scroll frame 1) -> must be skipped, not duplicated!
            sequence.append(pil_frames[1].copy())

    in_bytes = []
    for pf in sequence:
        b = BytesIO()
        pf.save(b, format="PNG")
        in_bytes.append(b.getvalue())

    out_bytes, w, h, is_partial, reason = stitch_visual_scroll_frames(in_bytes)
    assert is_partial is False, f"Unexpected partial: {reason}"
    assert w == 1000
    assert h == 140 + 25 * 64


def test_visual_stitcher_rejects_false_card_match_when_90pct_dark_background():
    """
    Simulate wide dark-mode Windows Settings cards where 92% of pixels are identical
    #2B2B2B card background and only a small 56px badge on the left differs per app.
    Verifies block-level MAE prevents matching App X against App Y.
    """
    win_w, win_h, sidebar_w, header_h = 1400, 700, 220, 150
    row_h, total_apps = 72, 24
    list_w = win_w - sidebar_w
    list_h = total_apps * row_h
    full_list = Image.new("RGB", (list_w, list_h), (32, 32, 36))
    draw = ImageDraw.Draw(full_list)
    for idx in range(total_apps):
        y0 = idx * row_h + 6
        y1 = (idx + 1) * row_h - 6
        # Identical dark card body across 92% of width
        draw.rectangle([20, y0, list_w - 20, y1], fill=(43, 43, 48))
        # Unique small badge ONLY in x=36..92 + distinct title stripe x=106..240
        badge_color = ((idx * 67) % 200 + 40, (idx * 131) % 200 + 40, (idx * 197) % 200 + 40)
        draw.rectangle([36, y0 + 16, 92, y1 - 16], fill=badge_color)
        draw.rectangle([106, y0 + 24, 140 + idx * 14, y0 + 38], fill=(235, 235, 240))

    scroll_view_h = win_h - header_h
    # Jump by 720px (> scroll_view_h = 550px) -> zero overlap, MUST detect gap, NOT match another card!
    frames = []
    for off in [0, 720]:
        fr = Image.new("RGB", (win_w, win_h), (28, 28, 32))
        fr.paste(full_list.crop((0, off, list_w, off + scroll_view_h)), (sidebar_w, header_h))
        b = BytesIO()
        fr.save(b, format="PNG")
        frames.append(b.getvalue())

    _, _, _, is_partial, reason = stitch_visual_scroll_frames(frames)
    assert is_partial is True
    assert "overlap" in reason.lower()


@pytest.mark.django_db
def test_stitch_frames_api_save_and_area_preview_with_jpeg_frames():
    user = User.objects.create_user(username="scroll_win_user", password="Password123!")
    client = APIClient()
    client.force_authenticate(user=user)

    png_frames, _ = _render_windows_settings_frames(total_apps=25, step_px=260)
    jpg_files = []
    for idx, fb in enumerate(png_frames):
        with Image.open(BytesIO(fb)) as im:
            jb = BytesIO()
            im.convert("RGB").save(jb, format="JPEG", quality=94)
            jpg_files.append(("frames", SimpleUploadedFile(f"f{idx}.jpg", jb.getvalue(), content_type="image/jpeg")))

    # Test save mode (Mode 2 Scrolling Window)
    multipart_data = {"mode": "save", "image_format": "PNG", "filename": "windows-settings-112"}
    files_list = [f[1] for f in jpg_files]
    resp = client.post(
        "/api/captures/stitch-frames/",
        {**multipart_data, "frames": files_list},
        format="multipart",
    )
    assert resp.status_code == 201
    assert resp.data["width"] == 1000
    assert resp.data["height"] == 140 + 25 * 64
    assert resp.data["is_partial"] is False

    # Test preview_for_area mode (Mode 3 Scrolling Window -> Select Area)
    files_list2 = [
        SimpleUploadedFile(f"f{idx}.jpg", f.file.getvalue(), content_type="image/jpeg")
        for idx, f in enumerate(files_list)
    ]
    resp2 = client.post(
        "/api/captures/stitch-frames/",
        {"mode": "preview_for_area", "frames": files_list2},
        format="multipart",
    )
    assert resp2.status_code == 200
    assert resp2.data["image_data"].startswith("data:image/png;base64,")
    assert resp2.data["height"] == 140 + 25 * 64


def test_visual_stitcher_matches_fast_scroll_up_to_80pct_viewport_without_duplicate():
    # Win height=640, header=140 -> scroll_view_h=500; fast scroll step=430px (86% of viewport!)
    frames, expected_full = _render_windows_settings_frames(total_apps=42, step_px=430)
    out_bytes, width, height, is_partial, _ = stitch_visual_scroll_frames(frames)

    expected_h = 140 + expected_full.shape[0]
    assert width == 1000
    assert is_partial is False
    assert height == expected_h
    with Image.open(BytesIO(out_bytes)) as im:
        assert im.size == (1000, expected_h)
