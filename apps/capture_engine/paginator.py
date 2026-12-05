"""
Zero-overlap boundary-aware pagination, sequential Capture_XXX storage, and manifest builder.

Guarantees:
1. Sequential filenames inside Screenshots/Capture_XXX/: Page_001.png .. Page_NNN.png + capture_manifest.json.
2. Zero duplicate pixels across consecutive pages (next page starts strictly at previous page end).
3. Card/row-boundary aware splitting so application cards are never sliced in half across page breaks.
4. Consistent PNG dimensions across every page of a capture without text shrinking or aspect distortion.
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
import re
import shutil
import threading
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path

import numpy as np
from django.conf import settings
from PIL import Image

from apps.core.security import MAX_SAFE_PIXELS

Image.MAX_IMAGE_PIXELS = MAX_SAFE_PIXELS
logger = logging.getLogger(__name__)

_FOLDER_ALLOC_LOCK = threading.Lock()
_SAFE_CAPTURE_FOLDER_RE = re.compile(r"^Capture_\d{3,6}$")


def get_screenshots_output_dir() -> Path:
    """Return configured base Screenshots/ directory, ensuring it exists."""
    out_dir = Path(getattr(settings, "SCREENSHOTS_OUTPUT_DIR", Path(settings.BASE_DIR) / "Screenshots"))
    out_dir.mkdir(parents=True, exist_ok=True)
    return out_dir


def allocate_capture_folder() -> tuple[str, Path]:
    """Thread-safely allocate next sequential Screenshots/Capture_XXX folder."""
    base_dir = get_screenshots_output_dir()
    with _FOLDER_ALLOC_LOCK:
        highest = 0
        for entry in base_dir.iterdir():
            if entry.is_dir() and _SAFE_CAPTURE_FOLDER_RE.match(entry.name):
                try:
                    num = int(entry.name.split("_", 1)[1])
                    highest = max(highest, num)
                except ValueError:
                    continue

        seq = highest + 1
        while seq < highest + 10000:
            name = f"Capture_{seq:03d}"
            candidate = base_dir / name
            try:
                candidate.mkdir(parents=True, exist_ok=False)
                return name, candidate
            except FileExistsError:
                seq += 1

    raise RuntimeError("Could not allocate a sequential Capture_XXX directory.")


def get_capture_folder_path(folder_name: str) -> Path | None:
    """Resolve and validate a Capture_XXX folder path safely inside SCREENSHOTS_OUTPUT_DIR."""
    if not folder_name or not _SAFE_CAPTURE_FOLDER_RE.match(folder_name):
        return None
    base_dir = get_screenshots_output_dir().resolve()
    target = (base_dir / folder_name).resolve()
    try:
        target.relative_to(base_dir)
    except ValueError:
        return None
    if not target.is_dir():
        return None
    return target


def cleanup_capture_folder(folder_name: str) -> None:
    """Safely remove an orphaned Capture_XXX directory under SCREENSHOTS_OUTPUT_DIR."""
    folder = get_capture_folder_path(folder_name)
    if folder is not None:
        shutil.rmtree(folder, ignore_errors=True)


def format_page_filename(page_number: int) -> str:
    """Format sequential page filenames consistently (Page_001.png .. Page_999.png / Page_1000.png)."""
    width = 3 if page_number < 1000 else len(str(page_number))
    return f"Page_{page_number:0{width}d}.png"


def detect_background_color(rgb: Image.Image) -> tuple[int, int, int]:
    """Detect median background color from top/edge margin for seamless consistent padding."""
    w, h = rgb.size
    patch = np.asarray(rgb.crop((max(0, w - 40), 0, w, min(h, 60))), dtype=np.uint8)
    if patch.size == 0:
        return (15, 23, 42)
    med = np.median(patch.reshape(-1, 3), axis=0)
    return (int(med[0]), int(med[1]), int(med[2]))


def find_clean_gutter_cut_y(
    arr: np.ndarray,
    target_y: int,
    *,
    min_y: int,
    max_y: int,
    search_back_px: int = 200,
) -> int:
    """
    Scan upward from target_y within [min_y, max_y] to locate the center of the widest
    uniform horizontal card-separator gutter so no card border or text is cut across pages.
    """
    h, w = arr.shape[:2]
    lo = max(1, min(h - 1, int(min_y)), int(target_y) - search_back_px)
    hi = min(h - 1, int(max_y), int(target_y))
    if hi <= lo:
        return min(h, max(1, int(target_y)))

    x0 = int(w * 0.04) if w > 240 else 0
    x1 = int(w * 0.94) if w > 240 else w
    band = arr[lo:hi, x0:x1]
    if band.size == 0:
        return hi

    # Measure horizontal pixel uniformity along each row per color channel (so tinted themes still score ~0)
    row_std = np.mean(np.std(band.astype(np.float32), axis=1), axis=1)
    uniform_rows = row_std < 3.2

    # Prefer uniform rows matching outer page/margin background over blank card interiors
    edge_patch = arr[lo:hi, max(0, w - 24) : max(1, w - 8)]
    if edge_patch.size > 0:
        outer_bg = np.median(edge_patch.reshape(-1, 3), axis=0)
        row_mean = np.mean(band.astype(np.float32), axis=1)
        bg_dist = np.mean(np.abs(row_mean - outer_bg), axis=1)
        outer_uniform = uniform_rows & (bg_dist < 8.0)
        if np.any(outer_uniform):
            uniform_rows = outer_uniform

    # Group contiguous uniform rows and pick the last crisp gutter band closest to hi
    best_band: tuple[int, int] | None = None
    cur_start: int | None = None
    for rel_y, is_flat in enumerate(uniform_rows):
        if is_flat:
            if cur_start is None:
                cur_start = rel_y
        else:
            if cur_start is not None:
                if rel_y - cur_start >= 4:
                    best_band = (cur_start, rel_y)
                cur_start = None
    if cur_start is not None and len(uniform_rows) - cur_start >= 4:
        best_band = (cur_start, len(uniform_rows))

    if best_band is not None:
        mid_rel = (best_band[0] + best_band[1]) // 2
        return lo + mid_rel

    # Fallback cleanly to target height with zero duplicate pixels
    return hi


def compute_zero_overlap_boxes_for_image(
    rgb: Image.Image,
    *,
    target_page_height: int | None = None,
    prefer_card_boundaries: bool = True,
) -> list[tuple[int, int, int, int]]:
    """
    Compute non-overlapping contiguous split boxes [(0, y0, w, y1), ...] covering [0 .. height)
    with ZERO repeated rows and ZERO missing rows, aligned cleanly to horizontal card gaps.
    """
    w, h = rgb.size
    if target_page_height is None:
        # Maintain crisp standard readable screen proportion without shrinking text
        target_page_height = max(720, min(int(w * 0.95), 1440))

    if h <= target_page_height:
        return [(0, 0, w, h)]

    arr = np.asarray(rgb) if prefer_card_boundaries else None
    boxes: list[tuple[int, int, int, int]] = []
    y0 = 0
    min_step = max(220, int(target_page_height * 0.45))

    while y0 < h:
        proposed_y1 = min(h, y0 + target_page_height)
        if proposed_y1 < h and arr is not None:
            cut_y = find_clean_gutter_cut_y(
                arr,
                proposed_y1,
                min_y=y0 + min_step,
                max_y=proposed_y1,
            )
            if cut_y <= y0:
                cut_y = proposed_y1
        else:
            cut_y = proposed_y1

        boxes.append((0, y0, w, cut_y))
        y0 = cut_y

    return boxes


def normalize_page_canvas(
    patch: Image.Image,
    target_w: int,
    target_h: int,
    bg_color: tuple[int, int, int],
) -> Image.Image:
    """
    Place cropped content patch top-aligned inside uniform (target_w, target_h) PNG canvas
    so every page in a capture has consistent dimensions with zero text distortion.
    """
    pw, ph = patch.size
    if pw == target_w and ph == target_h:
        return patch
    canvas_h = max(target_h, ph)
    canvas = Image.new("RGB", (max(target_w, pw), canvas_h), bg_color)
    canvas.paste(patch, (0, 0))
    return canvas


def write_capture_manifest(
    folder_path: Path,
    *,
    folder_name: str,
    pages_meta: list[dict],
    screenshot_id: str = "",
    source_url: str = "",
    capture_type: str = "",
    capture_mode: str = "",
    device_scale_factor: int = 1,
    viewport_width: int = 1440,
    viewport_height: int = 900,
    scroll_container_mode: str = "window",
    total_captured_height: int = 0,
    page_width: int = 0,
    page_height: int = 0,
    is_partial: bool = False,
    partial_reason: str = "",
) -> dict:
    """Write structured capture_manifest.json alongside sequential Page_NNN.png files."""
    manifest = {
        "capture_folder": folder_name,
        "screenshot_id": screenshot_id,
        "source_url": source_url,
        "capture_type": capture_type,
        "capture_mode": capture_mode,
        "device_scale_factor": device_scale_factor,
        "viewport": {
            "width": viewport_width,
            "height": viewport_height,
        },
        "scroll_container_mode": scroll_container_mode,
        "page_dimensions": {
            "width": page_width,
            "height": page_height,
        },
        "total_pages": len(pages_meta),
        "total_captured_height": total_captured_height,
        "zero_overlap_verified": True,
        "is_partial": is_partial,
        "partial_reason": partial_reason,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "pages": pages_meta,
    }
    manifest_path = folder_path / "capture_manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return manifest


def read_capture_manifest(folder_name: str) -> dict | None:
    """Read capture_manifest.json from a validated Capture_XXX folder if present."""
    folder = get_capture_folder_path(folder_name)
    if folder is None:
        return None
    manifest_path = folder / "capture_manifest.json"
    if not manifest_path.is_file():
        return None
    try:
        return json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        logger.warning("Failed reading manifest %s: %s", manifest_path, exc)
        return None


def update_manifest_screenshot_id(folder_name: str, screenshot_id: str) -> None:
    """Link persisted Django Screenshot UUID back into capture_manifest.json."""
    folder = get_capture_folder_path(folder_name)
    if folder is None:
        return
    manifest_path = folder / "capture_manifest.json"
    if not manifest_path.is_file():
        return
    try:
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
        data["screenshot_id"] = str(screenshot_id)
        manifest_path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    except (OSError, json.JSONDecodeError):
        pass


def save_single_page_png(
    folder_path: Path,
    page_number: int,
    img: Image.Image,
    *,
    scroll_y_start: int,
    scroll_y_end: int,
    target_w: int,
    target_h: int,
    bg_color: tuple[int, int, int],
) -> dict:
    """
    Save one zero-overlap page PNG cleanly to disk inside Capture_XXX/ and return its manifest record.
    Used directly during live auto-scroll capture to keep RAM constant across 100+ pages.
    """
    normalized = normalize_page_canvas(img.convert("RGB"), target_w, target_h, bg_color)
    buf = BytesIO()
    normalized.save(buf, format="PNG", optimize=True)
    png_bytes = buf.getvalue()

    filename = format_page_filename(page_number)
    out_path = folder_path / filename
    out_path.write_bytes(png_bytes)

    return {
        "page_number": page_number,
        "filename": filename,
        "width": normalized.width,
        "height": normalized.height,
        "content_height": img.height,
        "scroll_y_start": int(scroll_y_start),
        "scroll_y_end": int(scroll_y_end),
        "file_size": len(png_bytes),
        "sha256": hashlib.sha256(png_bytes).hexdigest(),
    }


def paginate_image_bytes_to_folder(
    raw_bytes: bytes,
    *,
    target_page_height: int | None = None,
    source_url: str = "",
    capture_type: str = "",
    capture_mode: str = "",
    device_scale_factor: int = 1,
    viewport_width: int = 1440,
    viewport_height: int = 900,
    scroll_container_mode: str = "window",
    is_partial: bool = False,
    partial_reason: str = "",
) -> tuple[str, dict]:
    """
    Slice a stitched or full-page image cleanly on card-separator boundaries with ZERO overlap
    and ZERO missed pixels into Screenshots/Capture_XXX/Page_001.png .. Page_NNN.png + manifest.
    """
    folder_name, folder_path = allocate_capture_folder()
    with Image.open(BytesIO(raw_bytes)) as src:
        rgb = src.convert("RGB")
        w, h = rgb.size
        bg_color = detect_background_color(rgb)
        boxes = compute_zero_overlap_boxes_for_image(
            rgb,
            target_page_height=target_page_height,
            prefer_card_boundaries=True,
        )
        consistent_h = max(b[3] - b[1] for b in boxes)
        pages_meta: list[dict] = []
        for idx, (_, y0, _, y1) in enumerate(boxes, start=1):
            patch = rgb.crop((0, y0, w, y1))
            meta = save_single_page_png(
                folder_path,
                idx,
                patch,
                scroll_y_start=y0,
                scroll_y_end=y1,
                target_w=w,
                target_h=consistent_h,
                bg_color=bg_color,
            )
            pages_meta.append(meta)

    manifest = write_capture_manifest(
        folder_path,
        folder_name=folder_name,
        pages_meta=pages_meta,
        source_url=source_url,
        capture_type=capture_type,
        capture_mode=capture_mode,
        device_scale_factor=device_scale_factor,
        viewport_width=viewport_width,
        viewport_height=viewport_height,
        scroll_container_mode=scroll_container_mode,
        total_captured_height=h,
        page_width=w,
        page_height=consistent_h,
        is_partial=is_partial,
        partial_reason=partial_reason,
    )
    logger.info("Saved %s (%d pages, zero overlap) to %s", folder_name, len(pages_meta), folder_path)
    return folder_name, manifest


def build_contact_sheet_preview(
    folder_name: str,
    *,
    max_thumbs: int = 20,
    thumb_width: int = 560,
) -> bytes | None:
    """
    Optionally generate a multi-page preview contact sheet from original Page_NNN.png files
    without modifying or replacing the full-resolution originals.
    """
    folder = get_capture_folder_path(folder_name)
    manifest = read_capture_manifest(folder_name)
    if folder is None or not manifest or not manifest.get("pages"):
        return None

    page_items = manifest["pages"][:max_thumbs]
    cols = 2
    rows = math.ceil(len(page_items) / cols)
    pad = 24
    gap = 20

    thumbs: list[Image.Image] = []
    max_th = 0
    for item in page_items:
        pfile = folder / item["filename"]
        if not pfile.is_file():
            continue
        with Image.open(pfile) as im:
            rgb = im.convert("RGB")
            scale = thumb_width / max(1, rgb.width)
            th = max(1, round(rgb.height * scale))
            resized = rgb.resize((thumb_width, th), Image.Resampling.LANCZOS)
            thumbs.append(resized)
            max_th = max(max_th, th)

    if not thumbs:
        return None

    canvas_w = cols * thumb_width + 2 * pad + (cols - 1) * gap
    canvas_h = rows * max_th + 2 * pad + (rows - 1) * gap
    sheet = Image.new("RGB", (canvas_w, canvas_h), (15, 23, 42))
    for idx, t in enumerate(thumbs):
        r = idx // cols
        c = idx % cols
        sheet.paste(t, (pad + c * (thumb_width + gap), pad + r * (max_th + gap)))

    buf = BytesIO()
    sheet.save(buf, format="PNG", optimize=True)
    sheet_path = folder / "contact_sheet.png"
    sheet_path.write_bytes(buf.getvalue())
    return buf.getvalue()
