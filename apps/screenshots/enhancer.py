"""
Optional non-destructive Text Clarity & Readability Enhancement pipeline.

Operates strictly on luminance/edge copies — original stored screenshots are never
mutated. Uses luminance-space edge-clamped unsharp masking, contrast/brightness
adjustment, and flat-region noise reduction to improve visual clarity without halos
or color shift. Cannot fabricate details that were not captured in source pixels.
"""

from __future__ import annotations

from io import BytesIO

import numpy as np
from PIL import Image, ImageFilter

from apps.core.security import MAX_SAFE_PIXELS
from apps.screenshots.models import Screenshot
from apps.screenshots.services import encode_image_bytes, save_screenshot_from_bytes

Image.MAX_IMAGE_PIXELS = MAX_SAFE_PIXELS


def enhance_image_readability(
    img: Image.Image,
    *,
    sharpness: int = 0,
    contrast: int = 0,
    brightness: int = 0,
    denoise: int = 0,
) -> Image.Image:
    """
    Apply optional enhancement filters to a copy of img and return a new RGB Image.
    All adjustment parameters default to 0 (no-op pixel pass-through).
    """
    sharp_amt = max(0, min(100, int(sharpness or 0)))
    contrast_amt = max(-40, min(50, int(contrast or 0)))
    bright_amt = max(-40, min(40, int(brightness or 0)))
    denoise_amt = max(0, min(100, int(denoise or 0)))

    rgb = img.convert("RGB")
    if sharp_amt == 0 and contrast_amt == 0 and bright_amt == 0 and denoise_amt == 0:
        return rgb.copy()

    # Work strictly in luminance (Y) channel so colors stay faithful and chromatic halos do not form
    ycbcr = rgb.convert("YCbCr")
    y_band, cb_band, cr_band = ycbcr.split()
    y_arr = np.asarray(y_band, dtype=np.float32)

    # 1. Edge-preserving noise reduction (only smooths low-variance speckle < 14 luma delta)
    if denoise_amt > 0:
        med = np.asarray(y_band.filter(ImageFilter.MedianFilter(size=3)), dtype=np.float32)
        diff = med - y_arr
        flat_weight = np.clip(1.0 - (np.abs(diff) / 14.0), 0.0, 1.0)
        blend = (denoise_amt / 100.0) * 0.72 * flat_weight
        y_arr = y_arr + diff * blend

    # 2. Brightness & contrast linear stretch around midpoint (128)
    if contrast_amt != 0 or bright_amt != 0:
        c_factor = 1.0 + (contrast_amt / 100.0) * 1.15
        b_shift = bright_amt * 1.8
        y_arr = (y_arr - 128.0) * c_factor + 128.0 + b_shift

    # 3. Edge-thresholded, halo-clamped text sharpness boost (Unsharp Mask on Y only)
    if sharp_amt > 0:
        y_u8 = Image.fromarray(np.clip(y_arr, 0, 255).astype(np.uint8), mode="L")
        blurred = np.asarray(y_u8.filter(ImageFilter.GaussianBlur(radius=1.0)), dtype=np.float32)
        detail = y_arr - blurred
        # Suppress amplifying noise floor (< 3.5 luma) and clamp extremes to avoid white/dark ringing
        edge_mask = np.abs(detail) >= 3.5
        gain = (sharp_amt / 100.0) * 1.15
        clamped_boost = np.clip(detail * gain, -26.0, 26.0)
        y_arr = np.where(edge_mask, y_arr + clamped_boost, y_arr)

    y_out = Image.fromarray(np.clip(np.rint(y_arr), 0, 255).astype(np.uint8), mode="L")
    enhanced = Image.merge("YCbCr", (y_out, cb_band, cr_band)).convert("RGB")
    return enhanced


def render_enhanced_copy_bytes(
    screenshot: Screenshot,
    *,
    sharpness: int = 0,
    contrast: int = 0,
    brightness: int = 0,
    denoise: int = 0,
    fmt: str = "PNG",
    quality: int = 92,
) -> tuple[bytes, str, str]:
    """Generate enhanced PNG/JPG bytes from a stored Screenshot without modifying the source."""
    with screenshot.image.open("rb") as fh:
        raw_bytes = fh.read()
    with Image.open(BytesIO(raw_bytes)) as img:
        enhanced = enhance_image_readability(
            img,
            sharpness=sharpness,
            contrast=contrast,
            brightness=brightness,
            denoise=denoise,
        )
        out_bytes, _, _, norm_fmt = encode_image_bytes(enhanced, fmt=fmt, quality=quality)
        ctype = "image/jpeg" if norm_fmt == "JPG" else "image/png"
        ext = "jpg" if norm_fmt == "JPG" else "png"
        return out_bytes, ctype, ext


def save_enhanced_screenshot_copy(
    screenshot: Screenshot,
    *,
    user,
    sharpness: int = 0,
    contrast: int = 0,
    brightness: int = 0,
    denoise: int = 0,
    filename: str = "",
) -> Screenshot:
    """Persist an enhanced version as a separate edited Screenshot copy (original intact)."""
    out_bytes, _, _ = render_enhanced_copy_bytes(
        screenshot,
        sharpness=sharpness,
        contrast=contrast,
        brightness=brightness,
        denoise=denoise,
        fmt="PNG",
    )
    base_name = filename.strip() or f"{screenshot.filename.rsplit('.', 1)[0]}-enhanced"
    return save_screenshot_from_bytes(
        user=user,
        raw_bytes=out_bytes,
        filename=base_name,
        image_format="PNG",
        source_url=screenshot.source_url,
        capture_type="edited",
        viewport_preset=screenshot.viewport_preset,
        viewport_width=screenshot.viewport_width,
        viewport_height=screenshot.viewport_height,
        parent_screenshot=screenshot,
        metadata={
            "enhanced_from": str(screenshot.id),
            "enhancement": {
                "sharpness": int(sharpness or 0),
                "contrast": int(contrast or 0),
                "brightness": int(brightness or 0),
                "denoise": int(denoise or 0),
            },
        },
    )
