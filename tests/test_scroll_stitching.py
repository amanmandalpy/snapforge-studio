"""Tests for the automatic scroll-and-stitch engine."""

from io import BytesIO

import numpy as np
from PIL import Image, ImageDraw

from apps.capture_engine.stitcher import CapturedTile, stitch_tiles


def _make_full_synthetic_page(width: int = 800, height: int = 2400) -> Image.Image:
    """Create a rich banded test image with numbered markers every 100px to detect any gap or duplicate."""
    img = Image.new("RGB", (width, height), (255, 255, 255))
    draw = ImageDraw.Draw(img)
    palette = [(239, 68, 68), (16, 185, 129), (59, 130, 246), (245, 158, 11), (139, 92, 246)]
    for idx, y in enumerate(range(0, height, 100)):
        color = palette[idx % len(palette)]
        draw.rectangle([20, y + 5, width - 20, min(height - 1, y + 90)], fill=color)
        draw.rectangle([40, y + 20, 180, y + 60], fill=(15, 23, 42))
    return img


def _crop_tile_bytes(page: Image.Image, y0: int, vh: int) -> bytes:
    tile = page.crop((0, y0, page.width, min(page.height, y0 + vh)))
    buf = BytesIO()
    tile.save(buf, format="PNG")
    return buf.getvalue()


def test_stitch_tiles_exact_seam_no_gaps_no_duplicates():
    source = _make_full_synthetic_page(width=800, height=2400)
    vh = 600
    # Overlapping scroll positions, including clamped bottom scroll (1800)
    positions = [0, 520, 1040, 1560, 1800]
    tiles = [
        CapturedTile(
            image_bytes=_crop_tile_bytes(source, y, vh),
            scroll_y=y,
            viewport_height=vh,
            total_height=source.height,
            dpr=1.0,
        )
        for y in positions
    ]

    stitched_bytes, w, h, is_partial, reason = stitch_tiles(tiles, max_height=40000, output_format="PNG")
    assert (w, h) == (800, 2400)
    assert is_partial is False
    assert reason == ""

    with Image.open(BytesIO(stitched_bytes)) as result:
        diff = np.abs(np.asarray(result.convert("RGB"), dtype=np.int16) - np.asarray(source, dtype=np.int16))
        assert float(np.mean(diff)) == 0.0


def test_stitch_tiles_enforces_max_height_limit():
    source = _make_full_synthetic_page(width=600, height=3000)
    tiles = [
        CapturedTile(
            image_bytes=_crop_tile_bytes(source, y, 600),
            scroll_y=y,
            viewport_height=600,
            total_height=3000,
            dpr=1.0,
        )
        for y in [0, 500, 1000, 1500, 2000]
    ]
    stitched_bytes, w, h, is_partial, reason = stitch_tiles(tiles, max_height=1800, output_format="PNG")
    assert w == 600
    assert h == 1800
    assert is_partial is True
    assert "1800" in reason
    assert len(stitched_bytes) > 0
