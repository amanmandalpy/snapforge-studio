"""Tests for Pillow image editing, non-destructive saving, and PNG/JPG/PDF exports."""

import re
import zipfile
from io import BytesIO

import pytest
from django.contrib.auth.models import User
from PIL import Image, ImageDraw

from apps.image_editor.services import apply_pillow_transforms, save_edited_screenshot_bytes
from apps.screenshots.services import export_screenshot_bytes, save_screenshot_from_bytes


def _sample_png_bytes(width: int = 800, height: int = 2400, rgba: bool = False) -> bytes:
    mode = "RGBA" if rgba else "RGB"
    img = Image.new(mode, (width, height), (240, 245, 255, 180) if rgba else (240, 245, 255))
    draw = ImageDraw.Draw(img)
    draw.rectangle([20, 20, width - 20, 200], fill=(99, 102, 241))
    draw.rectangle([20, height - 220, width - 20, height - 20], fill=(16, 185, 129))
    buf = BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


@pytest.mark.django_db
def test_exports_png_jpg_and_tall_pdfs():
    user = User.objects.create_user(username="exporter", password="Password123!")
    raw = _sample_png_bytes(width=1000, height=16000, rgba=True)
    ss = save_screenshot_from_bytes(
        user=user,
        raw_bytes=raw,
        filename="ultra-tall-test",
        image_format="PNG",
        source_url="https://example.com/tall",
    )
    assert ss.width == 1000
    assert ss.height == 16000
    assert ss.thumbnail.name

    # PNG export
    png_b, ctype, ext = export_screenshot_bytes(ss, fmt="PNG")
    assert (ctype, ext) == ("image/png", "png")
    with Image.open(BytesIO(png_b)) as im:
        assert im.size == (1000, 16000)

    # JPG export
    jpg_b, ctype, ext = export_screenshot_bytes(ss, fmt="JPG", quality=85)
    assert (ctype, ext) == ("image/jpeg", "jpg")
    with Image.open(BytesIO(jpg_b)) as im:
        assert im.format == "JPEG"
        assert im.size == (1000, 16000)

    # Continuous PDF export on > 14,000px image
    pdf_cont, ctype, ext = export_screenshot_bytes(ss, fmt="PDF", pdf_mode="continuous")
    assert (ctype, ext) == ("application/pdf", "pdf")
    assert pdf_cont.startswith(b"%PDF-")

    # Multi-page PDF export slices tall image across multiple pages cleanly
    pdf_multi, ctype, ext = export_screenshot_bytes(ss, fmt="PDF", pdf_mode="multipage")
    assert (ctype, ext) == ("application/pdf", "pdf")
    assert pdf_multi.startswith(b"%PDF-")
    # Pillow writes /Count N in Pages catalog
    counts = re.findall(rb"/Count\s+(\d+)", pdf_multi)
    assert counts and int(counts[-1]) >= 2

    # Readable Multi-Column PNG_GRID & JPG_GRID convert 16:1 strip into readable multi-column sheet
    grid_png, ctype, ext = export_screenshot_bytes(ss, fmt="PNG_GRID")
    assert (ctype, ext) == ("image/png", "png")
    with Image.open(BytesIO(grid_png)) as gm:
        assert gm.width >= 3000
        assert gm.height < 6500
        assert gm.height / gm.width < 2.2

    grid_jpg, ctype, ext = export_screenshot_bytes(ss, fmt="JPG_GRID", quality=88)
    assert (ctype, ext) == ("image/jpeg", "jpg")
    with Image.open(BytesIO(grid_jpg)) as gj:
        assert gj.format == "JPEG"
        assert gj.width >= 3000

    # Split Pages ZIP produces readable individual page PNGs covering full height
    zip_bytes, ctype, ext = export_screenshot_bytes(ss, fmt="ZIP_PAGES")
    assert (ctype, ext) == ("application/zip", "zip")
    with zipfile.ZipFile(BytesIO(zip_bytes), "r") as zf:
        names = zf.namelist()
        assert len(names) >= 10
        assert names[0] == "page_01.png"
        with Image.open(BytesIO(zf.read("page_01.png"))) as p1:
            assert p1.width == 1000
            assert p1.height <= 1600

    # Verify HTTP endpoints serve readable grid layout, zero-zoom pages API, and ZIP pages cleanly
    from rest_framework.test import APIClient
    api = APIClient()
    api.force_authenticate(user=user)
    grid_resp = api.get(f"/api/screenshots/{ss.id}/image/?layout=grid")
    assert grid_resp.status_code == 200
    assert grid_resp["Content-Type"] == "image/png"

    pages_resp = api.get(f"/api/screenshots/{ss.id}/pages/")
    assert pages_resp.status_code == 200
    pages_payload = pages_resp.json()
    assert pages_payload["total_pages"] >= 10
    assert pages_payload["pages"][0]["page"] == 1
    assert pages_payload["total_sheets"] >= 5
    assert pages_payload["sheets"][0]["sheet"] == 1

    page1_resp = api.get(f"/api/screenshots/{ss.id}/image/?page=1")
    assert page1_resp.status_code == 200
    assert page1_resp["Content-Type"] == "image/png"
    with Image.open(BytesIO(page1_resp.content)) as p1_framed:
        assert p1_framed.width == 1000
        assert p1_framed.height <= 950

    sheet1_resp = api.get(f"/api/screenshots/{ss.id}/image/?sheet=1")
    assert sheet1_resp.status_code == 200
    assert sheet1_resp["Content-Type"] == "image/png"
    with Image.open(BytesIO(sheet1_resp.content)) as s1_img:
        assert s1_img.width <= 1920
        assert s1_img.height <= 960

    combined_resp = api.get(f"/api/screenshots/{ss.id}/image/?layout=combined")
    assert combined_resp.status_code == 200
    assert combined_resp["Content-Type"] == "image/png"
    with Image.open(BytesIO(combined_resp.content)) as cmb_img:
        assert 2000 <= cmb_img.width <= 3200
        assert cmb_img.height >= 2000

    dl_sheets = api.get(f"/api/screenshots/{ss.id}/download/?format=zip_sheets")
    assert dl_sheets.status_code == 200
    assert dl_sheets["Content-Type"] == "application/zip"

    page_bad = api.get(f"/api/screenshots/{ss.id}/image/?page=999")
    assert page_bad.status_code == 400

    dl_zip = api.get(f"/api/screenshots/{ss.id}/download/?format=zip_pages")
    assert dl_zip.status_code == 200
    assert dl_zip["Content-Type"] == "application/zip"


@pytest.mark.django_db
def test_pillow_transforms_and_non_destructive_edit():
    user = User.objects.create_user(username="editor_user", password="Password123!")
    raw = _sample_png_bytes(width=800, height=600)
    orig = save_screenshot_from_bytes(user=user, raw_bytes=raw, filename="original-shot")

    # Apply crop + rotate + blur preserving original
    edited = apply_pillow_transforms(
        original=orig,
        user=user,
        operations={
            "crop": {"x": 50, "y": 50, "width": 400, "height": 300},
            "rotate": 90,
            "blur_regions": [{"x": 10, "y": 10, "width": 80, "height": 80, "radius": 12}],
        },
        save_mode="copy",
        filename="cropped-rotated",
    )
    orig.refresh_from_db()
    assert orig.width == 800 and orig.height == 600
    assert edited.id != orig.id
    assert edited.parent_screenshot_id == orig.id
    assert edited.width == 300 and edited.height == 400
    assert edited.capture_type == "edited"

    # Explicit overwrite updates in place
    raw_small = _sample_png_bytes(width=200, height=150)
    updated = save_edited_screenshot_bytes(
        original=edited,
        user=user,
        raw_bytes=raw_small,
        save_mode="overwrite",
        filename="cropped-rotated-v2",
    )
    assert updated.id == edited.id
    assert (updated.width, updated.height) == (200, 150)
