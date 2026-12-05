"""
Server-side Pillow image editing and versioned persistence services.
"""

from __future__ import annotations

from io import BytesIO

from django.core.files.base import ContentFile
from PIL import Image, ImageFilter

from apps.core.security import (
    MAX_SAFE_PIXELS,
    ImageValidationError,
    sanitize_filename,
    validate_uploaded_image,
)
from apps.screenshots.models import Screenshot
from apps.screenshots.services import (
    encode_image_bytes,
    generate_thumbnail_bytes,
    save_screenshot_from_bytes,
)

Image.MAX_IMAGE_PIXELS = MAX_SAFE_PIXELS


def save_edited_screenshot_bytes(
    *,
    original: Screenshot,
    user,
    raw_bytes: bytes,
    save_mode: str = "copy",
    filename: str = "",
    image_format: str | None = None,
    quality: int = 92,
) -> Screenshot:
    """
    Validate edited image bytes and either create a new edited copy (preserving
    original) or overwrite the existing screenshot when explicitly requested.
    """
    validate_uploaded_image(raw_bytes)
    target_format = (image_format or original.image_format or "PNG").upper()
    if target_format == "JPEG":
        target_format = "JPG"

    if save_mode == "overwrite":
        encoded_bytes, width, height, norm_fmt = encode_image_bytes(
            raw_bytes, fmt=target_format, quality=quality
        )
        thumb_bytes = generate_thumbnail_bytes(encoded_bytes)

        base_name = sanitize_filename(
            filename or original.filename,
            default=sanitize_filename(original.filename),
        )
        ext = "jpg" if norm_fmt == "JPG" else "png"
        final_filename = f"{base_name}.{ext}"

        if original.image:
            original.image.delete(save=False)
        if original.thumbnail:
            original.thumbnail.delete(save=False)

        original.filename = final_filename
        original.image_format = norm_fmt
        original.width = width
        original.height = height
        original.file_size = len(encoded_bytes)
        original.image.save(final_filename, ContentFile(encoded_bytes), save=False)
        original.thumbnail.save(f"{base_name}_thumb.jpg", ContentFile(thumb_bytes), save=False)
        original.save()
        return original

    # Default: preserve original screenshot intact and save new edited version
    base_name = sanitize_filename(
        filename or f"{original.filename.rsplit('.', 1)[0]}-edited",
        default="edited-screenshot",
    )
    return save_screenshot_from_bytes(
        user=user,
        raw_bytes=raw_bytes,
        filename=base_name,
        image_format=target_format,
        quality=quality,
        source_url=original.source_url,
        capture_type="edited",
        viewport_preset=original.viewport_preset,
        viewport_width=original.viewport_width,
        viewport_height=original.viewport_height,
        parent_screenshot=original,
        metadata={"edited_from": str(original.id)},
    )


def apply_pillow_transforms(
    *,
    original: Screenshot,
    user,
    operations: dict,
    save_mode: str = "copy",
    filename: str = "",
    image_format: str | None = None,
    quality: int = 92,
) -> Screenshot:
    """
    Apply programmatic Pillow transforms (crop, resize, rotate, flip, blur_regions)
    to a stored screenshot safely.
    """
    with original.image.open("rb") as fh:
        raw_bytes = fh.read()

    with Image.open(BytesIO(raw_bytes)) as img:
        working = img.convert("RGBA") if img.mode not in ("RGB", "RGBA") else img.copy()

    # 1. Crop
    crop = operations.get("crop")
    if isinstance(crop, dict):
        w, h = working.size
        x = max(0, int(crop.get("x", 0)))
        y = max(0, int(crop.get("y", 0)))
        cw = int(crop.get("width", 0))
        ch = int(crop.get("height", 0))
        if cw <= 0 or ch <= 0 or x >= w or y >= h:
            raise ImageValidationError("Invalid crop coordinates.")
        x2 = min(w, x + cw)
        y2 = min(h, y + ch)
        working = working.crop((x, y, x2, y2))

    # 2. Rotate (exact 90-degree increments or arbitrary)
    rotate_deg = operations.get("rotate")
    if rotate_deg is not None and int(rotate_deg) != 0:
        deg = int(rotate_deg) % 360
        if deg == 90:
            working = working.transpose(Image.Transpose.ROTATE_270)  # clockwise 90
        elif deg == 270 or deg == -90:
            working = working.transpose(Image.Transpose.ROTATE_90)   # counter-clockwise 90
        elif deg == 180:
            working = working.transpose(Image.Transpose.ROTATE_180)
        else:
            working = working.rotate(-deg, expand=True, resample=Image.Resampling.BICUBIC)

    # 3. Flip
    flip = operations.get("flip")
    if flip == "horizontal":
        working = working.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
    elif flip == "vertical":
        working = working.transpose(Image.Transpose.FLIP_TOP_BOTTOM)

    # 4. Blur regions (for privacy redaction)
    blur_regions = operations.get("blur_regions") or []
    if isinstance(blur_regions, list):
        w, h = working.size
        for region in blur_regions:
            if not isinstance(region, dict):
                continue
            rx = max(0, int(region.get("x", 0)))
            ry = max(0, int(region.get("y", 0)))
            rw = int(region.get("width", 0))
            rh = int(region.get("height", 0))
            radius = max(4, min(40, int(region.get("radius", 16))))
            if rw <= 0 or rh <= 0 or rx >= w or ry >= h:
                continue
            rx2 = min(w, rx + rw)
            ry2 = min(h, ry + rh)
            patch = working.crop((rx, ry, rx2, ry2)).filter(ImageFilter.GaussianBlur(radius=radius))
            working.paste(patch, (rx, ry))

    # 5. Resize
    resize = operations.get("resize")
    if isinstance(resize, dict):
        rw = int(resize.get("width", 0))
        rh = int(resize.get("height", 0))
        if rw < 16 or rh < 16 or rw > 12000 or rh > 40000:
            raise ImageValidationError("Resize dimensions must be between 16px and 12000x40000px.")
        working = working.resize((rw, rh), Image.Resampling.LANCZOS)

    out_bytes, _, _, _ = encode_image_bytes(
        working,
        fmt=image_format or original.image_format or "PNG",
        quality=quality,
    )
    return save_edited_screenshot_bytes(
        original=original,
        user=user,
        raw_bytes=out_bytes,
        save_mode=save_mode,
        filename=filename,
        image_format=image_format,
        quality=quality,
    )
