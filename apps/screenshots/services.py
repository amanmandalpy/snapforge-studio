"""Image storage, thumbnail generation, and PNG/JPG/PDF export services."""

from __future__ import annotations

import math
import zipfile
from io import BytesIO
from urllib.parse import urlparse

import numpy as np
from django.conf import settings
from django.core.files.base import ContentFile
from PIL import Image, ImageDraw, ImageFont

from apps.capture_engine.paginator import (
    find_clean_gutter_cut_y,
    get_capture_folder_path,
    read_capture_manifest,
)
from apps.core.security import MAX_SAFE_PIXELS, ensure_sufficient_storage, sanitize_filename
from apps.screenshots.models import Screenshot

Image.MAX_IMAGE_PIXELS = MAX_SAFE_PIXELS

PDF_MAX_POINTS = 14000.0  # Safe limit below Adobe/PDF 14,400pt (200 inch) cap


def _load_manifest_and_folder(screenshot: Screenshot):
    folder_name = getattr(screenshot, "capture_folder", "") or (screenshot.metadata or {}).get("capture_folder", "")
    if not folder_name:
        return None, None
    folder = get_capture_folder_path(folder_name)
    manifest = read_capture_manifest(folder_name)
    if folder is None or not manifest or not manifest.get("pages"):
        return None, None
    return folder, manifest


def _load_copy_manifest(screenshot: Screenshot):
    """
    Use pre-sliced Capture_XXX pages for clipboard copy only when every page
    fits cleanly in a single desktop screen height (<= 960px) so pasted text stays
    at 100% readable size without vertical shrinking.
    """
    folder, manifest = _load_manifest_and_folder(screenshot)
    if not folder or not manifest:
        return None, None
    max_h = max(int(p.get("content_height") or p.get("height") or 0) for p in manifest["pages"])
    if max_h > 960:
        return None, None
    return folder, manifest


def _compose_grid_bitmap(
    patches: list[Image.Image],
    labels: list[str],
    *,
    cols: int,
    bg_color: tuple[int, int, int],
    border_color: tuple[int, int, int],
    badge_bg: tuple[int, int, int],
    text_color: tuple[int, int, int],
    pad: int = 20,
    gap_x: int = 20,
    gap_y: int = 22,
    header_h: int = 38,
    font_size: int = 18,
    max_output_width: int | None = None,
) -> Image.Image:
    """Arrange equal-width image slices into a high-contrast labelled grid canvas."""
    col_w = max(p.width for p in patches)
    cell_slice_h = max(p.height for p in patches)
    cell_h = header_h + cell_slice_h
    rows = max(1, math.ceil(len(patches) / cols))

    out_w = cols * col_w + (cols - 1) * gap_x + 2 * pad
    out_h = rows * cell_h + (rows - 1) * gap_y + 2 * pad

    canvas = Image.new("RGB", (out_w, out_h), bg_color)
    draw = ImageDraw.Draw(canvas)
    font = ImageFont.load_default(size=font_size)

    for idx, patch in enumerate(patches):
        r = idx // cols
        c = idx % cols
        dest_x = pad + c * (col_w + gap_x)
        dest_y = pad + r * (cell_h + gap_y)
        draw.rounded_rectangle(
            [dest_x, dest_y, dest_x + col_w - 1, dest_y + header_h - 6],
            radius=6,
            fill=badge_bg,
            outline=border_color,
        )
        draw.text((dest_x + 12, dest_y + 7), labels[idx], fill=text_color, font=font)
        img_y = dest_y + header_h
        canvas.paste(patch, (dest_x, img_y))
        draw.rectangle(
            [dest_x - 1, img_y - 1, dest_x + patch.width, img_y + patch.height],
            outline=border_color,
            width=1,
        )

    if max_output_width and out_w > max_output_width:
        scale = max_output_width / out_w
        canvas = canvas.resize(
            (max_output_width, max(1, round(out_h * scale))),
            Image.Resampling.LANCZOS,
        )
    return canvas


def _detect_canvas_palette(
    rgb: Image.Image,
) -> tuple[tuple[int, int, int], tuple[int, int, int], tuple[int, int, int], tuple[int, int, int]]:
    """Choose dark or light chrome palette matching the top-left of the image."""
    w, h = rgb.size
    sample = np.asarray(rgb.crop((0, 0, min(w, 80), min(h, 80))))
    is_dark = float(np.mean(sample)) < 128.0
    if is_dark:
        return (15, 23, 42), (51, 65, 85), (30, 41, 59), (226, 232, 240)
    return (241, 245, 249), (203, 213, 225), (226, 232, 240), (15, 23, 42)


def compute_readable_page_boxes(
    width: int,
    height: int,
    *,
    overlap: int = 0,
    max_page_height: int = 820,
    image_rgb: Image.Image | None = None,
) -> list[tuple[int, int, int, int]]:
    """
    Split a vertical capture into screen-sized sections (<= 880px tall by default)
    aligned to horizontal row/card gutters (when image_rgb is supplied) so text lines
    and UI cards are not cut in half across sequential parts.
    """
    w = max(1, int(width))
    h = max(1, int(height))
    page_h = max(680, min(int(w * 0.86), int(max_page_height)))
    if h <= page_h:
        return [(0, 0, w, h)]

    arr = np.asarray(image_rgb) if image_rgb is not None else None
    ov = min(max(0, int(overlap)), page_h // 6)
    min_step = max(220, int(page_h * 0.45))
    boxes: list[tuple[int, int, int, int]] = []
    y0 = 0
    while y0 < h:
        proposed_y1 = min(h, y0 + page_h)
        if proposed_y1 < h and arr is not None:
            cut_y = find_clean_gutter_cut_y(
                arr,
                proposed_y1,
                min_y=y0 + min_step,
                max_y=proposed_y1,
                search_back_px=220,
            )
            y1 = cut_y if cut_y > y0 else proposed_y1
        else:
            y1 = proposed_y1
        boxes.append((0, y0, w, y1))
        if y1 >= h:
            break
        y0 = max(y0 + 1, y1 - ov) if ov > 0 else y1
    return boxes


def _frame_part_with_outside_label(
    patch: Image.Image,
    label: str,
    palette: tuple[tuple[int, int, int], tuple[int, int, int], tuple[int, int, int], tuple[int, int, int]],
    *,
    header_h: int = 36,
) -> Image.Image:
    """Attach a Part X/N label bar strictly above original pixels without covering content."""
    bg_color, border_color, badge_bg, text_color = palette
    w, ph = patch.size
    framed = Image.new("RGB", (w, ph + header_h), bg_color)
    draw = ImageDraw.Draw(framed)
    font = ImageFont.load_default(size=16)
    draw.rectangle([0, 0, w - 1, header_h - 2], fill=badge_bg, outline=border_color)
    draw.text((14, 9), label, fill=text_color, font=font)
    framed.paste(patch, (0, header_h))
    return framed


def compute_composite_plan(
    width: int,
    height: int,
    *,
    cols: int | None = None,
    fit_width: int | None = None,
) -> dict:
    """
    Calculate output dimensions and readability guidance for Mode C side-by-side composites
    without forcing mandatory 2048px downscaling unless explicitly requested via fit_width.
    """
    w = max(1, int(width))
    h = max(1, int(height))
    aspect = h / w
    if cols is not None and 2 <= int(cols) <= 5:
        resolved_cols = int(cols)
    else:
        resolved_cols = max(2, min(5, math.ceil(math.sqrt(aspect * 1.45))))

    pad = 24
    gap_x = 24
    header_h = 44
    overlap = min(64, max(24, h // 40)) if h > int(w * 1.8) else 0
    step_h = math.ceil(h / resolved_cols)
    slice_h = min(h, step_h + overlap)

    raw_w = resolved_cols * w + (resolved_cols - 1) * gap_x + 2 * pad
    raw_h = slice_h + header_h + 2 * pad

    target_fit = int(fit_width) if fit_width and int(fit_width) > 0 else None
    if target_fit and raw_w > target_fit:
        scale = target_fit / raw_w
        out_w = target_fit
        out_h = max(1, round(raw_h * scale))
    else:
        out_w = raw_w
        out_h = raw_h

    warning_message = ""
    if out_w > 2600:
        warning_message = (
            f"Composite width ({out_w}px across {resolved_cols} columns) may make small text tiny when "
            "fit-to-screen in standard viewers. View at 100%+ zoom or use Mode B (Sequential Parts)."
        )
    elif target_fit and raw_w > target_fit:
        pct = round((out_w / raw_w) * 100)
        warning_message = (
            f"Optional {target_fit}px width cap scales composite to {pct}% of native pixels. "
            "Keep native 1:1 or use Mode B for zero-shrink text."
        )

    return {
        "columns": resolved_cols,
        "native_composite_width": raw_w,
        "native_composite_height": raw_h,
        "output_width": out_w,
        "output_height": out_h,
        "fit_width": target_fit,
        "is_wide_warning": bool(warning_message),
        "warning_message": warning_message,
    }


def _to_rgb(img: Image.Image) -> Image.Image:
    """Flatten alpha transparency onto crisp white canvas for JPEG/PDF output."""
    if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
        rgba = img.convert("RGBA")
        bg = Image.new("RGB", rgba.size, (255, 255, 255))
        bg.paste(rgba, mask=rgba.split()[3])
        return bg
    if img.mode != "RGB":
        return img.convert("RGB")
    return img


def encode_image_bytes(
    raw_or_image: bytes | Image.Image,
    fmt: str = "PNG",
    quality: int = 92,
) -> tuple[bytes, int, int, str]:
    """Encode a PIL Image or raw image bytes cleanly into PNG or JPG bytes."""
    norm_fmt = "JPG" if fmt.upper() in {"JPG", "JPEG"} else "PNG"
    quality = max(10, min(100, int(quality)))

    if isinstance(raw_or_image, bytes):
        img = Image.open(BytesIO(raw_or_image))
        should_close = True
    else:
        img = raw_or_image
        should_close = False

    try:
        width, height = img.size
        buf = BytesIO()
        if norm_fmt == "JPG":
            rgb = _to_rgb(img)
            rgb.save(buf, format="JPEG", quality=quality, optimize=True)
        else:
            out_img = img if img.mode in ("RGB", "RGBA") else img.convert("RGBA")
            out_img.save(buf, format="PNG", optimize=True)
        return buf.getvalue(), width, height, norm_fmt
    finally:
        if should_close:
            img.close()


def generate_thumbnail_bytes(raw_bytes: bytes, max_width: int = 520, max_height: int = 380) -> bytes:
    """
    Create a crisp preview thumbnail.

    For extremely tall webpage screenshots, captures the top hero portion cropped to
    a clean aspect ratio so the history gallery preview remains sharp and readable.
    """
    with Image.open(BytesIO(raw_bytes)) as img:
        w, h = img.size
        if h > w * 2.2:
            crop_h = min(h, int(w * 1.45))
            img = img.crop((0, 0, w, crop_h))
        rgb = _to_rgb(img)
        rgb.thumbnail((max_width, max_height), Image.Resampling.LANCZOS)
        buf = BytesIO()
        rgb.save(buf, format="JPEG", quality=84, optimize=True)
        return buf.getvalue()


def derive_default_filename(source_url: str, capture_type: str) -> str:
    """Generate a clean human-readable base filename from URL or capture type."""
    if source_url:
        parsed = urlparse(source_url)
        host = (parsed.hostname or "webpage").replace("www.", "")
        path_slug = parsed.path.strip("/").replace("/", "-")[:40]
        raw = f"{host}-{path_slug}" if path_slug else host
        return sanitize_filename(raw, default="webpage")
    return sanitize_filename(f"snapforge-{capture_type}", default="screenshot")


def save_screenshot_from_bytes(
    *,
    user,
    raw_bytes: bytes,
    filename: str = "",
    image_format: str = "PNG",
    quality: int = 92,
    source_url: str = "",
    capture_type: str = "full_page",
    viewport_preset: str = "desktop",
    viewport_width: int = 1440,
    viewport_height: int = 900,
    parent_screenshot: Screenshot | None = None,
    is_partial: bool = False,
    partial_reason: str = "",
    metadata: dict | None = None,
) -> Screenshot:
    """Encode, generate thumbnail, and persist a Screenshot record to PostgreSQL + media."""
    ensure_sufficient_storage(
        settings.MEDIA_ROOT,
        required_bytes=len(raw_bytes) + 2 * 1024 * 1024,
        min_free_mb=int(getattr(settings, "MIN_FREE_STORAGE_MB", 25)),
    )
    encoded_bytes, width, height, norm_fmt = encode_image_bytes(
        raw_bytes, fmt=image_format, quality=quality
    )
    thumb_bytes = generate_thumbnail_bytes(encoded_bytes)

    base_name = sanitize_filename(filename) if filename else derive_default_filename(
        source_url, capture_type
    )
    ext = "jpg" if norm_fmt == "JPG" else "png"
    final_filename = f"{base_name}.{ext}"

    screenshot = Screenshot(
        user=user,
        filename=final_filename,
        image_format=norm_fmt,
        width=width,
        height=height,
        file_size=len(encoded_bytes),
        source_url=source_url,
        capture_type=capture_type,
        viewport_preset=viewport_preset,
        viewport_width=viewport_width,
        viewport_height=viewport_height,
        parent_screenshot=parent_screenshot,
        is_partial=is_partial,
        partial_reason=partial_reason,
        metadata=metadata or {},
    )
    screenshot.image.save(final_filename, ContentFile(encoded_bytes), save=False)
    screenshot.thumbnail.save(f"{base_name}_thumb.jpg", ContentFile(thumb_bytes), save=False)
    screenshot.save()
    return screenshot


def build_readable_grid_image(
    img: Image.Image,
    *,
    cols: int | None = None,
    fit_width: int | None = None,
) -> Image.Image:
    """
    Rearrange a tall vertical screenshot into side-by-side columns (2-5 columns).
    Preserves 100% native pixel resolution unless fit_width is explicitly provided.
    """
    rgb = _to_rgb(img)
    w, h = rgb.size
    if h <= int(w * 1.8) and (cols is None or int(cols) < 2):
        return rgb

    aspect = h / max(1, w)
    if cols is not None and 2 <= int(cols) <= 5:
        resolved_cols = int(cols)
    else:
        resolved_cols = max(2, min(5, math.ceil(math.sqrt(aspect * 1.45))))

    overlap = min(64, max(24, h // 40)) if h > int(w * 1.8) else 0
    step_h = math.ceil(h / resolved_cols)
    slice_h = min(h, step_h + overlap)

    bg_color, border_color, badge_bg, text_color = _detect_canvas_palette(rgb)
    patches = []
    labels = []
    for c in range(resolved_cols):
        y0 = max(0, c * step_h - (overlap if c > 0 else 0))
        y1 = min(h, y0 + slice_h)
        if y0 >= h:
            break
        patches.append(rgb.crop((0, y0, w, y1)))
        labels.append(f"Part {c + 1} / {resolved_cols}")

    target_max_w = int(fit_width) if fit_width and int(fit_width) > 0 else None
    return _compose_grid_bitmap(
        patches,
        labels,
        cols=len(patches),
        bg_color=bg_color,
        border_color=border_color,
        badge_bg=badge_bg,
        text_color=text_color,
        pad=24,
        gap_x=24,
        header_h=44,
        font_size=20,
        max_output_width=target_max_w,
    )


def export_screenshot_bytes(
    screenshot: Screenshot,
    *,
    fmt: str = "PNG",
    quality: int = 92,
    pdf_mode: str = "continuous",
    cols: int | None = None,
    fit_width: int | None = None,
    include_labels: bool = False,
) -> tuple[bytes, str, str]:
    """
    Export an existing Screenshot across Modes A, B, and C:
      - Mode A: Continuous full-res PNG / JPG / PDF
      - Mode B: Sequential boundary-aware PNG pages (ZIP_PAGES / PDF multipage)
      - Mode C: 2-5 column side-by-side composite (PNG_GRID / JPG_GRID)
    Preserves native pixel resolution unless fit_width is explicitly set.
    """
    fmt_upper = fmt.upper().strip()
    quality = max(10, min(100, int(quality)))
    opt_fit_w = int(fit_width) if fit_width and int(fit_width) > 0 else None

    with screenshot.image.open("rb") as fh:
        source_bytes = fh.read()

    with Image.open(BytesIO(source_bytes)) as img:
        if fmt_upper == "PNG":
            out, _, _, _ = encode_image_bytes(img, fmt="PNG", quality=quality)
            return out, "image/png", "png"

        if fmt_upper in {"JPG", "JPEG"}:
            out, _, _, _ = encode_image_bytes(img, fmt="JPG", quality=quality)
            return out, "image/jpeg", "jpg"

        if fmt_upper == "PNG_GRID":
            grid = build_readable_grid_image(img, cols=cols, fit_width=opt_fit_w)
            out, _, _, _ = encode_image_bytes(grid, fmt="PNG", quality=quality)
            return out, "image/png", "png"

        if fmt_upper == "JPG_GRID":
            grid = build_readable_grid_image(img, cols=cols, fit_width=opt_fit_w)
            out, _, _, _ = encode_image_bytes(grid, fmt="JPG", quality=quality)
            return out, "image/jpeg", "jpg"

        if fmt_upper == "ZIP_PAGES":
            folder, manifest = _load_manifest_and_folder(screenshot)
            if folder and manifest and not include_labels and not opt_fit_w:
                zip_buf = BytesIO()
                with zipfile.ZipFile(zip_buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
                    for p in manifest["pages"]:
                        pfile = folder / p["filename"]
                        if pfile.is_file():
                            zf.write(pfile, arcname=p["filename"])
                    mfile = folder / "capture_manifest.json"
                    if mfile.is_file():
                        zf.write(mfile, arcname="capture_manifest.json")
                return zip_buf.getvalue(), "application/zip", "zip"

            zip_buf = BytesIO()
            if folder and manifest:
                m_pages = manifest["pages"]
                total_parts = len(m_pages)
                with zipfile.ZipFile(zip_buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
                    for part_idx, p in enumerate(m_pages, start=1):
                        pfile = folder / p["filename"]
                        if not pfile.is_file():
                            continue
                        with Image.open(pfile) as pim:
                            patch = _to_rgb(pim)
                            if include_labels:
                                palette = _detect_canvas_palette(patch)
                                patch = _frame_part_with_outside_label(
                                    patch,
                                    f"Part {part_idx}/{total_parts}  ·  Native {patch.width}×{patch.height} px",
                                    palette,
                                )
                            if opt_fit_w and patch.width > opt_fit_w:
                                sc = opt_fit_w / patch.width
                                patch = patch.resize(
                                    (opt_fit_w, max(1, round(patch.height * sc))),
                                    Image.Resampling.LANCZOS,
                                )
                            pbuf = BytesIO()
                            patch.save(pbuf, format="PNG", optimize=True)
                            zf.writestr(f"page_{part_idx:02d}.png", pbuf.getvalue())
                return zip_buf.getvalue(), "application/zip", "zip"

            rgb = _to_rgb(img)
            w, h = rgb.size
            boxes = compute_readable_page_boxes(w, h, overlap=0, image_rgb=rgb)
            total_parts = len(boxes)
            palette = _detect_canvas_palette(rgb)

            with zipfile.ZipFile(zip_buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
                for page_idx, box in enumerate(boxes, start=1):
                    patch = rgb.crop(box)
                    if include_labels and total_parts > 1:
                        patch = _frame_part_with_outside_label(
                            patch,
                            f"Part {page_idx}/{total_parts}  ·  Native {patch.width}×{patch.height} px",
                            palette,
                        )
                    if opt_fit_w and patch.width > opt_fit_w:
                        sc = opt_fit_w / patch.width
                        patch = patch.resize(
                            (opt_fit_w, max(1, round(patch.height * sc))),
                            Image.Resampling.LANCZOS,
                        )
                    pbuf = BytesIO()
                    patch.save(pbuf, format="PNG", optimize=True)
                    zf.writestr(f"page_{page_idx:02d}.png", pbuf.getvalue())
            return zip_buf.getvalue(), "application/zip", "zip"

        if fmt_upper == "ZIP_SHEETS":
            folder, manifest = _load_manifest_and_folder(screenshot)
            sheet_cap = opt_fit_w
            if folder and manifest:
                total_sheets = max(1, math.ceil(len(manifest["pages"]) / 2))
                zip_buf = BytesIO()
                with zipfile.ZipFile(zip_buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
                    for sheet_idx in range(1, total_sheets + 1):
                        sb, _, _ = _render_sheet_from_folder(
                            folder,
                            manifest["pages"],
                            sheet_idx,
                            fmt="PNG",
                            quality=quality,
                            max_output_width=sheet_cap,
                        )
                        zf.writestr(f"sheet_{sheet_idx:02d}.png", sb)
                return zip_buf.getvalue(), "application/zip", "zip"

            rgb = _to_rgb(img)
            w, h = rgb.size
            boxes = compute_readable_page_boxes(w, h, overlap=0, image_rgb=rgb)
            total_sheets = max(1, math.ceil(len(boxes) / 2))
            zip_buf = BytesIO()
            with zipfile.ZipFile(zip_buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
                for sheet_idx in range(1, total_sheets + 1):
                    sb, _, _ = _render_sheet_from_rgb(
                        rgb,
                        boxes,
                        sheet_idx,
                        fmt="PNG",
                        quality=quality,
                        max_output_width=sheet_cap,
                    )
                    zf.writestr(f"sheet_{sheet_idx:02d}.png", sb)
            return zip_buf.getvalue(), "application/zip", "zip"

        if fmt_upper == "PDF":
            folder, manifest = _load_manifest_and_folder(screenshot)
            if pdf_mode == "multipage" and folder and manifest and len(manifest["pages"]) >= 1:
                buf = BytesIO()
                pages_imgs: list[Image.Image] = []
                for p in manifest["pages"]:
                    pfile = folder / p["filename"]
                    if pfile.is_file():
                        with Image.open(pfile) as pim:
                            pages_imgs.append(_to_rgb(pim).copy())
                if pages_imgs:
                    max_dim = max(pages_imgs[0].width, pages_imgs[0].height)
                    resolution = max(72.0, (max_dim / PDF_MAX_POINTS) * 72.0)
                    pages_imgs[0].save(
                        buf,
                        format="PDF",
                        save_all=True,
                        append_images=pages_imgs[1:],
                        resolution=resolution,
                        quality=quality,
                    )
                    for im_p in pages_imgs:
                        im_p.close()
                    return buf.getvalue(), "application/pdf", "pdf"

            rgb = _to_rgb(img)
            w, h = rgb.size
            buf = BytesIO()

            if pdf_mode == "multipage" and h > int(w * 1.45):
                # Slice seamlessly into standard-proportioned portrait pages (~A4 ratio)
                slice_height = max(800, min(int(w * 1.4142), 10000))
                pages: list[Image.Image] = []
                for y0 in range(0, h, slice_height):
                    y1 = min(h, y0 + slice_height)
                    pages.append(rgb.crop((0, y0, w, y1)))
                resolution = max(72.0, (max(w, slice_height) / PDF_MAX_POINTS) * 72.0)
                pages[0].save(
                    buf,
                    format="PDF",
                    save_all=True,
                    append_images=pages[1:],
                    resolution=resolution,
                    quality=quality,
                )
            else:
                # Full continuous single-page PDF keeping 100% of pixels intact
                max_dim = max(w, h)
                resolution = 72.0 if max_dim <= PDF_MAX_POINTS else (max_dim / PDF_MAX_POINTS) * 72.0
                rgb.save(buf, format="PDF", resolution=resolution, quality=quality)

            return buf.getvalue(), "application/pdf", "pdf"

    raise ValueError(
        f"Unsupported export format '{fmt}'. Choose PNG, JPG, PNG_GRID, JPG_GRID, ZIP_PAGES, ZIP_SHEETS, or PDF."
    )


def _render_sheet_from_rgb(
    rgb: Image.Image,
    boxes: list[tuple[int, int, int, int]],
    sheet_number: int,
    *,
    fmt: str = "PNG",
    quality: int = 92,
    max_output_width: int | None = 1920,
) -> tuple[bytes, str, str]:
    """Render 1 or 2 consecutive page slices side-by-side (optional width cap)."""
    total_pages = len(boxes)
    total_sheets = max(1, math.ceil(total_pages / 2))
    if sheet_number < 1 or sheet_number > total_sheets:
        raise ValueError(f"Requested sheet {sheet_number} is out of range (1..{total_sheets}).")

    idx0 = (sheet_number - 1) * 2
    pair = boxes[idx0 : idx0 + 2]
    bg_color, border_color, badge_bg, text_color = _detect_canvas_palette(rgb)
    patches = [rgb.crop(box) for box in pair]
    labels = [f"Sheet {sheet_number}/{total_sheets}  ·  Part {idx0 + i + 1} of {total_pages}" for i in range(len(pair))]

    canvas = _compose_grid_bitmap(
        patches,
        labels,
        cols=len(pair),
        bg_color=bg_color,
        border_color=border_color,
        badge_bg=badge_bg,
        text_color=text_color,
        pad=16,
        gap_x=18,
        gap_y=18,
        header_h=34,
        font_size=16,
        max_output_width=max_output_width,
    )
    norm_fmt = "JPG" if fmt.upper() in {"JPG", "JPEG"} else "PNG"
    out_bytes, _, _, _ = encode_image_bytes(canvas, fmt=norm_fmt, quality=quality)
    return out_bytes, ("image/jpeg" if norm_fmt == "JPG" else "image/png"), ("jpg" if norm_fmt == "JPG" else "png")


def _render_sheet_from_folder(
    folder,
    manifest_pages: list[dict],
    sheet_number: int,
    *,
    fmt: str = "PNG",
    quality: int = 92,
    max_output_width: int | None = 1920,
) -> tuple[bytes, str, str]:
    """Compose a 2-column sheet directly from saved Page_NNN.png files (optional width cap)."""
    total_pages = len(manifest_pages)
    total_sheets = max(1, math.ceil(total_pages / 2))
    if sheet_number < 1 or sheet_number > total_sheets:
        raise ValueError(f"Requested sheet {sheet_number} is out of range (1..{total_sheets}).")

    idx0 = (sheet_number - 1) * 2
    pair = manifest_pages[idx0 : idx0 + 2]
    patches: list[Image.Image] = []
    for p in pair:
        with Image.open(folder / p["filename"]) as pim:
            ch = int(p.get("content_height") or pim.height)
            patches.append(_to_rgb(pim).crop((0, 0, pim.width, min(pim.height, ch))).copy())

    bg_color, border_color, badge_bg, text_color = _detect_canvas_palette(patches[0])
    labels = [f"Sheet {sheet_number}/{total_sheets}  ·  Part {idx0 + i + 1} of {total_pages}" for i in range(len(patches))]
    canvas = _compose_grid_bitmap(
        patches,
        labels,
        cols=len(patches),
        bg_color=bg_color,
        border_color=border_color,
        badge_bg=badge_bg,
        text_color=text_color,
        pad=16,
        gap_x=18,
        gap_y=18,
        header_h=34,
        font_size=16,
        max_output_width=max_output_width,
    )
    for patch in patches:
        patch.close()

    norm_fmt = "JPG" if fmt.upper() in {"JPG", "JPEG"} else "PNG"
    out_bytes, _, _, _ = encode_image_bytes(canvas, fmt=norm_fmt, quality=quality)
    return out_bytes, ("image/jpeg" if norm_fmt == "JPG" else "image/png"), ("jpg" if norm_fmt == "JPG" else "png")


def get_screenshot_pages_info(screenshot: Screenshot) -> dict:
    """Return ordered metadata for zero-zoom 1-column pages AND 2-column crisp sheets."""
    folder, manifest = _load_manifest_and_folder(screenshot)
    if folder and manifest:
        m_pages = manifest["pages"]
        total = len(m_pages)
        total_sheets = max(1, math.ceil(total / 2))
        sheets = []
        for s_idx in range(1, total_sheets + 1):
            i0 = (s_idx - 1) * 2
            pair = m_pages[i0 : i0 + 2]
            sheets.append(
                {
                    "sheet": s_idx,
                    "total": total_sheets,
                    "part_start": i0 + 1,
                    "part_end": i0 + len(pair),
                    "y_start": pair[0]["scroll_y_start"],
                    "y_end": pair[-1]["scroll_y_end"],
                    "columns": len(pair),
                    "image_url": f"/api/screenshots/{screenshot.id}/image/?sheet={s_idx}",
                }
            )
        return {
            "screenshot_id": str(screenshot.id),
            "filename": screenshot.filename,
            "capture_folder": manifest.get("capture_folder", screenshot.capture_folder),
            "zero_overlap_verified": manifest.get("zero_overlap_verified", True),
            "width": manifest.get("page_dimensions", {}).get("width") or screenshot.width,
            "height": manifest.get("total_captured_height") or screenshot.height,
            "total_pages": total,
            "total_sheets": total_sheets,
            "combined_url": f"/api/screenshots/{screenshot.id}/image/?layout=combined",
            "composite_plan": compute_composite_plan(
                manifest.get("page_dimensions", {}).get("width") or screenshot.width,
                manifest.get("total_captured_height") or screenshot.height,
            ),
            "pages": [
                {
                    "page": p["page_number"],
                    "total": total,
                    "filename": p["filename"],
                    "y_start": p["scroll_y_start"],
                    "y_end": p["scroll_y_end"],
                    "width": p["width"],
                    "height": p["height"],
                    "image_url": f"/api/screenshots/{screenshot.id}/image/?page={p['page_number']}",
                    "raw_url": f"/api/screenshots/{screenshot.id}/image/?page={p['page_number']}&raw=1",
                }
                for p in m_pages
            ],
            "sheets": sheets,
        }

    w = int(screenshot.width or 0)
    h = int(screenshot.height or 0)
    if w <= 0 or h <= 0:
        with screenshot.image.open("rb") as fh:
            with Image.open(fh) as img:
                w, h = img.size

    with screenshot.image.open("rb") as fh:
        with Image.open(fh) as img:
            boxes = compute_readable_page_boxes(w, h, image_rgb=_to_rgb(img))
    total = len(boxes)
    total_sheets = max(1, math.ceil(total / 2))

    sheets = []
    for s_idx in range(1, total_sheets + 1):
        i0 = (s_idx - 1) * 2
        pair = boxes[i0 : i0 + 2]
        p_start = i0 + 1
        p_end = i0 + len(pair)
        sheets.append(
            {
                "sheet": s_idx,
                "total": total_sheets,
                "part_start": p_start,
                "part_end": p_end,
                "y_start": pair[0][1],
                "y_end": pair[-1][3],
                "columns": len(pair),
                "image_url": f"/api/screenshots/{screenshot.id}/image/?sheet={s_idx}",
            }
        )

    return {
        "screenshot_id": str(screenshot.id),
        "filename": screenshot.filename,
        "capture_folder": "",
        "zero_overlap_verified": True,
        "width": w,
        "height": h,
        "total_pages": total,
        "total_sheets": total_sheets,
        "combined_url": f"/api/screenshots/{screenshot.id}/image/?layout=combined",
        "composite_plan": compute_composite_plan(w, h),
        "pages": [
            {
                "page": idx,
                "total": total,
                "y_start": y0,
                "y_end": y1,
                "width": w,
                "height": y1 - y0,
                "image_url": f"/api/screenshots/{screenshot.id}/image/?page={idx}",
                "raw_url": f"/api/screenshots/{screenshot.id}/image/?page={idx}&raw=1",
            }
            for idx, (_, y0, _, y1) in enumerate(boxes, start=1)
        ],
        "sheets": sheets,
    }


def export_screenshot_sheet_bytes(
    screenshot: Screenshot,
    sheet_number: int,
    *,
    fmt: str = "PNG",
    quality: int = 92,
    fit_width: int | None = 1920,
) -> tuple[bytes, str, str]:
    """Render a 2-column readable sheet (optionally capped by fit_width)."""
    folder, manifest = _load_manifest_and_folder(screenshot)
    if folder and manifest:
        return _render_sheet_from_folder(
            folder,
            manifest["pages"],
            sheet_number,
            fmt=fmt,
            quality=quality,
            max_output_width=fit_width,
        )

    with screenshot.image.open("rb") as fh:
        source_bytes = fh.read()
    with Image.open(BytesIO(source_bytes)) as img:
        rgb = _to_rgb(img)
        w, h = rgb.size
        boxes = compute_readable_page_boxes(w, h, image_rgb=rgb)
        return _render_sheet_from_rgb(
            rgb,
            boxes,
            sheet_number,
            fmt=fmt,
            quality=quality,
            max_output_width=fit_width,
        )


def build_combined_copy_image(
    screenshot: Screenshot,
    *,
    quality: int = 92,
    cols: int | None = None,
    fit_width: int | None = None,
) -> tuple[bytes, str]:
    """
    Combine ALL sections of a tall screenshot into a single high-clarity widescreen
    grid PNG at 1:1 native pixel resolution (unless fit_width is explicitly provided).
    """
    folder, manifest = _load_copy_manifest(screenshot)
    if folder and manifest and len(manifest["pages"]) >= 2:
        m_pages = manifest["pages"][:36]
        patches: list[Image.Image] = []
        for p in m_pages:
            with Image.open(folder / p["filename"]) as pim:
                ch = int(p.get("content_height") or pim.height)
                patches.append(_to_rgb(pim).crop((0, 0, pim.width, min(pim.height, ch))).copy())
    else:
        with screenshot.image.open("rb") as fh:
            source_bytes = fh.read()
        with Image.open(BytesIO(source_bytes)) as img:
            rgb = _to_rgb(img)
            w, h = rgb.size
            boxes = compute_readable_page_boxes(w, h, max_page_height=820, image_rgb=rgb)
            if len(boxes) <= 1:
                out_b, _, _, _ = encode_image_bytes(rgb, fmt="PNG", quality=quality)
                return out_b, "image/png"
            patches = [rgb.crop(box).copy() for box in boxes[:36]]

    total = len(patches)
    orig_w = patches[0].width
    bg_color, border_color, badge_bg, text_color = _detect_canvas_palette(patches[0])

    if cols is not None and 2 <= int(cols) <= 5:
        resolved_cols = int(cols)
    elif total == 2:
        resolved_cols = 2
    else:
        resolved_cols = 3 if orig_w <= 1400 else 2

    labels = [f"Part {idx + 1} of {total}" for idx in range(total)]
    canvas = _compose_grid_bitmap(
        patches,
        labels,
        cols=resolved_cols,
        bg_color=bg_color,
        border_color=border_color,
        badge_bg=badge_bg,
        text_color=text_color,
        pad=16,
        gap_x=16,
        gap_y=18,
        header_h=34,
        font_size=18,
        max_output_width=(int(fit_width) if fit_width and int(fit_width) > 0 else None),
    )
    for patch in patches:
        patch.close()

    out_b, _, _, _ = encode_image_bytes(canvas, fmt="PNG", quality=quality)
    return out_b, "image/png"


def export_screenshot_page_bytes(
    screenshot: Screenshot,
    page_number: int,
    *,
    fmt: str = "PNG",
    quality: int = 92,
    with_header: bool = True,
    fit_width: int | None = None,
) -> tuple[bytes, str, str]:
    """
    Render a single 100%-scale readable screen-height page (`page_number`, 1-based).
    """
    opt_fit_w = int(fit_width) if fit_width and int(fit_width) > 0 else None
    folder, manifest = _load_manifest_and_folder(screenshot)
    if folder and manifest:
        m_pages = manifest["pages"]
        total = len(m_pages)
        if page_number < 1 or page_number > total:
            raise ValueError(f"Requested page {page_number} is out of range (1..{total}).")
        page_file = folder / m_pages[page_number - 1]["filename"]
        if not with_header and not opt_fit_w and fmt.upper() == "PNG" and page_file.is_file():
            return page_file.read_bytes(), "image/png", "png"
        with Image.open(page_file) as pim:
            rgb_page = _to_rgb(pim)
            w, ph = rgb_page.size
            if with_header and total > 1:
                palette = _detect_canvas_palette(rgb_page)
                label = f"Part {page_number}/{total}  ·  100% Native ({w}×{ph} px)"
                out_img = _frame_part_with_outside_label(rgb_page, label, palette)
            else:
                out_img = rgb_page
            if opt_fit_w and out_img.width > opt_fit_w:
                sc = opt_fit_w / out_img.width
                out_img = out_img.resize(
                    (opt_fit_w, max(1, round(out_img.height * sc))),
                    Image.Resampling.LANCZOS,
                )
            norm_fmt = "JPG" if fmt.upper() in {"JPG", "JPEG"} else "PNG"
            out_bytes, _, _, _ = encode_image_bytes(out_img, fmt=norm_fmt, quality=quality)
            return out_bytes, ("image/jpeg" if norm_fmt == "JPG" else "image/png"), ("jpg" if norm_fmt == "JPG" else "png")

    with screenshot.image.open("rb") as fh:
        source_bytes = fh.read()

    with Image.open(BytesIO(source_bytes)) as img:
        rgb = _to_rgb(img)
        w, h = rgb.size
        boxes = compute_readable_page_boxes(w, h, image_rgb=rgb)
        total = len(boxes)
        if page_number < 1 or page_number > total:
            raise ValueError(f"Requested page {page_number} is out of range (1..{total}).")

        patch = rgb.crop(boxes[page_number - 1])
        if with_header and total > 1:
            palette = _detect_canvas_palette(rgb)
            label = f"Part {page_number}/{total}  ·  100% Native ({w}×{patch.height} px)"
            out_img = _frame_part_with_outside_label(patch, label, palette)
        else:
            out_img = patch
        if opt_fit_w and out_img.width > opt_fit_w:
            sc = opt_fit_w / out_img.width
            out_img = out_img.resize(
                (opt_fit_w, max(1, round(out_img.height * sc))),
                Image.Resampling.LANCZOS,
            )

        norm_fmt = "JPG" if fmt.upper() in {"JPG", "JPEG"} else "PNG"
        out_bytes, _, _, _ = encode_image_bytes(out_img, fmt=norm_fmt, quality=quality)
        content_type = "image/jpeg" if norm_fmt == "JPG" else "image/png"
        ext = "jpg" if norm_fmt == "JPG" else "png"
        return out_bytes, content_type, ext
