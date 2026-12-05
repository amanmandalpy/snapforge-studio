"""
Computer-vision vertical scroll stitcher for live getDisplayMedia screen/window frames.

Designed for native desktop windows (e.g., Windows Settings, Explorer, Slack, PDF
viewers) where a fixed top header and/or fixed left sidebar remain stationary
while the main content area scrolls vertically, even if focus rings change or
the mouse cursor moves over the list.
"""

from __future__ import annotations

from io import BytesIO

import numpy as np
from PIL import Image

from apps.core.security import MAX_SAFE_PIXELS

Image.MAX_IMAGE_PIXELS = MAX_SAFE_PIXELS


def _detect_stationary_regions(arrays: list[np.ndarray]) -> tuple[int, int, int, int]:
    """
    Compare consecutive frames to identify stationary top/bottom bars and sidebars.

    Uses per-pixel median transition differences (when >= 3 scrolling transitions
    exist) so one-time focus changes (e.g. clicking out of 'Search apps') or
    transient mouse cursor movements do not shrink the detected fixed header.
    """
    h, w = arrays[0].shape[:2]
    if len(arrays) < 2:
        return 0, h, 0, w

    diffs: list[np.ndarray] = []
    for i in range(1, min(len(arrays), 12)):
        d = np.mean(
            np.abs(arrays[i].astype(np.int16) - arrays[i - 1].astype(np.int16)),
            axis=2,
        )
        if float(np.mean(d)) < 0.35:
            continue
        diffs.append(d.astype(np.float32))

    if not diffs:
        return 0, h, 0, w

    if len(diffs) >= 3:
        # Take the 60th-percentile diff across transitions to ignore one-off focus/cursor glitches
        ref_diff = np.percentile(np.stack(diffs, axis=0), 60, axis=0)
    else:
        ref_diff = np.mean(np.stack(diffs, axis=0), axis=0)

    active_mask = ref_diff > 8.0

    # Require >= 4% of row pixels active so tiny mouse pointers in headers don't drag y_top up
    row_activity = np.mean(active_mask, axis=1)
    active_rows = np.where(row_activity > 0.04)[0]
    if len(active_rows) < 40:
        return 0, h, 0, w

    y_top = int(active_rows[0])
    y_bot = int(active_rows[-1]) + 1

    if y_bot - y_top < max(80, int(h * 0.25)):
        y_top, y_bot = 0, h

    col_activity = np.mean(active_mask[y_top:y_bot, :], axis=0)
    active_cols = np.where(col_activity > 0.03)[0]
    if len(active_cols) >= 60:
        x_left = int(active_cols[0])
        x_right = int(active_cols[-1]) + 1
        if x_left < int(w * 0.06):
            x_left = 0
        if w - x_right < int(w * 0.06):
            x_right = w
    else:
        x_left, x_right = 0, w

    if x_right - x_left > 120:
        x_right = max(x_left + 100, x_right - min(24, int(w * 0.02)))

    return y_top, y_bot, x_left, x_right


def _match_scroll_delta(
    prev_arr: np.ndarray,
    curr_arr: np.ndarray,
    y_top: int,
    y_bot: int,
    x_left: int,
    x_right: int,
) -> tuple[int, str]:
    """
    Find exact vertical scroll offset between prev_arr and curr_arr across the full
    scrollable area [y_top : y_bot].

    Returns (dy_pixels, status) where status is:
      - 'down': valid downward scroll (dy >= 4)
      - 'stationary_or_up': window did not scroll down (dy <= 3) -> caller must skip frame!
      - 'no_overlap': frames do not overlap -> caller handles scroll gap
    """
    scroll_h = y_bot - y_top
    if scroll_h < 60:
        return 0, "no_overlap"

    mx0 = x_left
    mx1 = max(mx0 + 40, x_right - 10)
    band_h = min(72, max(40, int(scroll_h * 0.14)))

    candidate_offsets = [0.22, 0.38, 0.0, 0.08, 0.54, 0.72, 0.86]
    prev_sub = prev_arr[:, mx0:mx1]
    curr_sub = curr_arr[:, mx0:mx1]

    prev_2x = prev_sub[:, ::2].astype(np.int16)
    curr_2x = curr_sub[:, ::2].astype(np.int16)

    best_dy = 0
    best_mae = float("inf")
    max_cand_global = y_bot - band_h

    for frac in candidate_offsets:
        strip_y = y_bot - band_h - int(scroll_h * frac)
        if strip_y < y_top + 4 or strip_y > max_cand_global:
            continue
        strip = prev_2x[strip_y : strip_y + band_h, :]
        if float(np.std(strip)) < 4.5:
            continue

        # Scan full scrollable range [y_top .. max_cand_global] to catch stationary (dy=0) or upward (dy<0) too!
        local_best_y = None
        local_best_mae = float("inf")
        for cand_y in range(y_top, max_cand_global + 1, 2):
            cand = curr_2x[cand_y : cand_y + band_h, :]
            mae = float(np.mean(np.abs(cand - strip)))
            if mae < local_best_mae:
                local_best_mae = mae
                local_best_y = cand_y

        if local_best_y is None:
            continue

        strip_full = prev_sub[strip_y : strip_y + band_h, :].astype(np.int16)
        fine_best_y = local_best_y
        fine_best_mae = float("inf")
        fine_outlier_mae = float("inf")
        strip_h_px, strip_w_px = strip_full.shape[:2]
        cell_h = min(16, strip_h_px)
        cell_w = max(24, min(64, strip_w_px // 6))

        for cand_y in range(max(y_top, local_best_y - 3), min(max_cand_global, local_best_y + 3) + 1):
            cand_full = curr_sub[cand_y : cand_y + band_h, :].astype(np.int16)
            diff_full = np.abs(cand_full - strip_full)
            mae = float(np.mean(diff_full))
            if mae < fine_best_mae:
                fine_best_mae = mae
                fine_best_y = cand_y
                # Allow at most 2 tiny outlier cells (e.g. a moving 16px mouse cursor) while
                # strictly rejecting mismatched app titles/badges spanning multiple cells
                cell_maes = [
                    float(np.mean(diff_full[by : by + cell_h, bx : bx + cell_w, :]))
                    for by in range(0, strip_h_px - cell_h + 1, cell_h)
                    for bx in range(0, strip_w_px - cell_w + 1, cell_w)
                ]
                cell_maes.sort()
                if len(cell_maes) >= 20:
                    fine_outlier_mae = cell_maes[-3]
                elif len(cell_maes) >= 8:
                    fine_outlier_mae = cell_maes[-2]
                else:
                    fine_outlier_mae = cell_maes[-1] if cell_maes else mae

        if fine_best_mae < 5.0 and fine_outlier_mae < 9.0 and fine_best_mae < best_mae:
            best_mae = fine_best_mae
            best_dy = strip_y - fine_best_y

        if best_mae < 1.2:
            break

    if best_mae < 5.0:
        if best_dy <= 3:
            return best_dy, "stationary_or_up"
        return best_dy, "down"
    return 0, "no_overlap"


def stitch_visual_scroll_frames(
    raw_frames: list[bytes],
    *,
    max_height: int = 40000,
    output_format: str = "PNG",
    quality: int = 92,
) -> tuple[bytes, int, int, bool, str]:
    """
    Stitch a sequence of overlapping screen/window frames captured while the user
    scrolls a window from top to bottom.

    Returns:
        (image_bytes, width_px, height_px, is_partial, partial_reason)
    """
    if not raw_frames:
        raise ValueError("No frames were provided to stitch.")

    arrays: list[np.ndarray] = []
    base_w, base_h = None, None
    for raw in raw_frames:
        with Image.open(BytesIO(raw)) as im:
            rgb = im.convert("RGB")
            if base_w is None:
                base_w, base_h = rgb.size
            elif rgb.size != (base_w, base_h):
                rgb = rgb.resize((base_w, base_h), Image.Resampling.LANCZOS)
            arr = np.asarray(rgb)
        if arrays:
            mae = float(
                np.mean(
                    np.abs(
                        arr[::4, ::4].astype(np.int16) - arrays[-1][::4, ::4].astype(np.int16)
                    )
                )
            )
            if mae < 0.7:
                continue
        arrays.append(arr)

    if not arrays:
        raise ValueError("No valid frames remained after decoding.")

    h, w = arrays[0].shape[:2]
    if len(arrays) == 1:
        buf = BytesIO()
        norm_fmt = "JPG" if output_format.upper() in {"JPG", "JPEG"} else "PNG"
        pil_one = Image.fromarray(arrays[0], mode="RGB")
        if norm_fmt == "JPG":
            pil_one.save(buf, format="JPEG", quality=quality, optimize=True)
        else:
            pil_one.save(buf, format="PNG", optimize=True)
        return buf.getvalue(), w, h, False, ""

    y_top, y_bot, x_left, x_right = _detect_stationary_regions(arrays)
    scroll_h = y_bot - y_top
    bottom_bar_h = h - y_bot

    sidebar_mask_x = 0
    sidebar_bg = None
    if x_left > 0:
        col_std = np.std(arrays[0][y_top:y_bot, :x_left].astype(np.float32), axis=(0, 2))
        textured_cols = np.where(col_std > 2.5)[0]
        if len(textured_cols) > 0:
            sidebar_mask_x = min(x_left, int(textured_cols[-1]) + 16)
            sidebar_patch = arrays[0][max(y_top, y_bot - 30) : y_bot, 4 : min(sidebar_mask_x, 60)]
            sidebar_bg = np.median(sidebar_patch.reshape(-1, 3), axis=0).astype(np.uint8)

    slices: list[tuple[np.ndarray, int]] = []
    has_gaps = False
    is_partial = False
    reasons: list[str] = []

    # Anchor on the cleanest initial top frame (if Frame 1 was stationary over Frame 0, replace cleanly)
    anchor_arr = arrays[0]
    slices.append((anchor_arr[:y_bot, :, :], 0))
    total_h = y_bot
    last_placed_arr = anchor_arr

    for i in range(1, len(arrays)):
        dy, match_status = _match_scroll_delta(
            last_placed_arr, arrays[i], y_top, y_bot, x_left, x_right
        )

        # Skip frames where only mouse pointer/focus changed or user briefly scrolled up
        if match_status == "stationary_or_up":
            continue

        if match_status == "no_overlap":
            dy = scroll_h
            has_gaps = True

        if total_h + dy + bottom_bar_h > max_height:
            allowed = max(0, max_height - bottom_bar_h - total_h)
            if allowed > 0:
                ext = arrays[i][y_bot - allowed : y_bot, :, :].copy()
                if sidebar_mask_x > 0 and sidebar_bg is not None:
                    ext[:, :sidebar_mask_x] = sidebar_bg
                slices.append((ext, total_h))
                total_h += allowed
            is_partial = True
            reasons.append(f"Reached max output height limit ({max_height} px).")
            break

        ext = arrays[i][y_bot - dy : y_bot, :, :].copy()
        if sidebar_mask_x > 0 and sidebar_bg is not None:
            ext[:, :sidebar_mask_x] = sidebar_bg
        slices.append((ext, total_h))
        total_h += dy
        last_placed_arr = arrays[i]

    if bottom_bar_h > 0 and total_h + bottom_bar_h <= max_height:
        slices.append((last_placed_arr[y_bot:h, :, :], total_h))
        total_h += bottom_bar_h

    if has_gaps:
        is_partial = True
        reasons.append(
            "One or more scroll jumps exceeded a single viewport height without overlap; scroll slightly slower for seamless stitching."
        )

    canvas = np.zeros((total_h, w, 3), dtype=np.uint8)
    for patch, dest_y in slices:
        ph = patch.shape[0]
        canvas[dest_y : dest_y + ph, :w] = patch

    stitched = Image.fromarray(canvas, mode="RGB")
    buf = BytesIO()
    norm_fmt = "JPG" if output_format.upper() in {"JPG", "JPEG"} else "PNG"
    if norm_fmt == "JPG":
        stitched.save(buf, format="JPEG", quality=max(10, min(100, quality)), optimize=True)
    else:
        stitched.save(buf, format="PNG", optimize=True)

    return buf.getvalue(), w, total_h, is_partial, " ".join(reasons)
