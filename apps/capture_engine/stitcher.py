"""
Intelligent vertical screenshot stitching engine with overlap deduplication,
subpixel seam refinement, dynamic height expansion, and memory bounds.
"""

from __future__ import annotations

from dataclasses import dataclass
from io import BytesIO

import numpy as np
from PIL import Image

from apps.core.security import MAX_SAFE_PIXELS

Image.MAX_IMAGE_PIXELS = MAX_SAFE_PIXELS


@dataclass
class CapturedTile:
    """Represents one captured viewport frame along a scrolled document."""

    image_bytes: bytes
    scroll_y: int
    viewport_height: int
    total_height: int
    dpr: float = 1.0


def _refine_overlap_offset(
    canvas_arr: np.ndarray,
    tile_arr: np.ndarray,
    expected_y_px: int,
    prev_bottom_px: int,
    search_window: int = 3,
) -> int:
    """
    Verify alignment around expected_y_px when overlapping the previous tile.

    Uses a tight ±search_window pixel check over a central horizontal strip
    (excluding right-edge scrollbar) ONLY when the overlap region has enough
    visual texture (std > 6.0) so flat/white backgrounds never drift.
    """
    overlap_px = prev_bottom_px - expected_y_px
    if overlap_px < 40:
        return expected_y_px

    tile_h, tile_w = tile_arr.shape[:2]
    band_h = min(40, overlap_px - 6, tile_h // 3)
    if band_h < 12 or tile_w < 60:
        return expected_y_px

    # Exclude left/right 8% margins (scrollbars / subtle borders)
    x0 = max(0, int(tile_w * 0.08))
    x1 = max(x0 + 20, int(tile_w * 0.88))

    tile_band = tile_arr[4 : 4 + band_h, x0:x1].astype(np.int16)
    if float(np.std(tile_band)) < 6.0:
        return expected_y_px

    best_y = expected_y_px
    best_mae = float("inf")
    expected_mae = float("inf")

    for delta in range(-search_window, search_window + 1):
        cand_y = expected_y_px + delta + 4
        if cand_y < 0 or cand_y + band_h > prev_bottom_px:
            continue
        canvas_band = canvas_arr[cand_y : cand_y + band_h, x0:x1].astype(np.int16)
        mae = float(np.mean(np.abs(canvas_band - tile_band)))
        if delta == 0:
            expected_mae = mae
        if mae < best_mae:
            best_mae = mae
            best_y = expected_y_px + delta

    # Only adjust from exact scroll_y if the shifted seam is meaningfully sharper
    if best_y != expected_y_px and best_mae + 1.5 < expected_mae:
        return best_y
    return expected_y_px


def stitch_tiles(
    tiles: list[CapturedTile],
    *,
    max_height: int = 160000,
    output_format: str = "PNG",
    quality: int = 92,
    allow_unordered: bool = False,
    compact_gaps: bool = False,
    overlap_search_window: int = 3,
) -> tuple[bytes, int, int, bool, str]:
    """
    Stitch captured viewport tiles into one seamless continuous high-res image.

    Supports both sequential top-to-bottom Mode A captures and interactive Mode B
    manual scroll/drag captures (ordering, deduplication, and zero blank gaps).

    Returns:
        (image_bytes, width_px, height_px, is_partial, partial_reason)
    """
    if not tiles:
        raise ValueError("Cannot stitch an empty list of tiles.")

    decoded_tiles: list[list] = []  # [arr, y_px, order_idx]
    max_w = 0
    is_partial = False
    partial_reasons: list[str] = []

    try:
        for order_idx, tile in enumerate(tiles):
            with Image.open(BytesIO(tile.image_bytes)) as pil_img:
                rgb_img = pil_img.convert("RGB")
                arr = np.asarray(rgb_img)
            h, w = arr.shape[:2]
            max_w = max(max_w, w)
            y_px = max(0, int(round(tile.scroll_y * tile.dpr)))
            decoded_tiles.append([arr, y_px, order_idx])

        if allow_unordered:
            decoded_tiles.sort(key=lambda item: (item[1], item[2]))
            # Deduplicate views captured at nearly identical scrollY (keep latest crisp capture)
            deduped: list[list] = []
            for item in decoded_tiles:
                if deduped and abs(item[1] - deduped[-1][1]) <= 4:
                    deduped[-1] = item
                else:
                    deduped.append(item)
            decoded_tiles = deduped

        if not decoded_tiles:
            raise ValueError("No valid tiles remained within image height bounds.")

        if not compact_gaps:
            # Classic exact coordinate projection for contiguous automatic scroll captures
            bounded_tiles: list[tuple[np.ndarray, int]] = []
            estimated_bottom = 0
            for arr, y_px, _ in decoded_tiles:
                h = arr.shape[0]
                if y_px >= max_height:
                    is_partial = True
                    partial_reasons.append(
                        f"Output height reached the configured maximum limit of {max_height} px."
                    )
                    break
                tile_bottom = y_px + h
                if tile_bottom > max_height:
                    allowed_h = max_height - y_px
                    arr = arr[:allowed_h, :, :]
                    tile_bottom = max_height
                    is_partial = True
                    partial_reasons.append(
                        f"Screenshot truncated at maximum allowed height ({max_height} px)."
                    )
                bounded_tiles.append((arr, y_px))
                estimated_bottom = max(estimated_bottom, tile_bottom)

            if not bounded_tiles:
                raise ValueError("No valid tiles remained within image height bounds.")

            final_height = min(max_height, max(1, estimated_bottom))
            canvas = np.full((final_height, max_w, 3), 255, dtype=np.uint8)
            prev_bottom_px = 0
            actual_max_bottom = 0

            for idx in range(len(bounded_tiles)):
                arr, expected_y = bounded_tiles[idx]
                tile_h = arr.shape[0]
                place_y = expected_y
                if idx > 0 and expected_y < prev_bottom_px:
                    place_y = _refine_overlap_offset(
                        canvas, arr, expected_y, prev_bottom_px, search_window=overlap_search_window
                    )
                if place_y >= final_height:
                    bounded_tiles[idx] = (None, 0)  # type: ignore[assignment]
                    continue

                if idx > 0 and place_y < prev_bottom_px:
                    crop_top = max(0, prev_bottom_px - place_y)
                    if crop_top >= tile_h:
                        bounded_tiles[idx] = (None, 0)  # type: ignore[assignment]
                        continue
                    paste_y = place_y + crop_top
                    paste_slice = arr[crop_top:, :, :]
                else:
                    paste_y = place_y
                    paste_slice = arr

                end_y = min(final_height, paste_y + paste_slice.shape[0])
                copy_h = end_y - paste_y
                if copy_h > 0:
                    copy_w = min(max_w, paste_slice.shape[1])
                    canvas[paste_y:end_y, :copy_w] = paste_slice[:copy_h, :copy_w]
                    prev_bottom_px = max(prev_bottom_px, end_y)
                    actual_max_bottom = max(actual_max_bottom, end_y)

                bounded_tiles[idx] = (None, 0)  # type: ignore[assignment]

            if actual_max_bottom > 0 and actual_max_bottom < final_height:
                canvas = canvas[:actual_max_bottom, :, :]
                final_height = actual_max_bottom
        else:
            # Compact-gap sequential stitching for Manual Scroll & Drag captures:
            # Removes overlaps without duplicate rows and avoids giant blank voids on scrollbar jumps.
            raw_chunks: list[tuple[np.ndarray, int, bool]] = []  # (slice_arr, divider_px_before, is_gap)
            prev_doc_bottom = 0
            total_out_h = 0
            gap_jumps = 0

            # Pre-allocate conservative canvas incrementally via chunk list
            # First align overlapping tiles using a rolling bottom buffer
            rolling_tail: np.ndarray | None = None
            rolling_bottom_doc = 0

            for idx, (arr, y_px, _) in enumerate(decoded_tiles):
                tile_h = arr.shape[0]
                if total_out_h >= max_height:
                    is_partial = True
                    partial_reasons.append(f"Reached max stitched height limit ({max_height} px).")
                    break

                if idx == 0:
                    allowed = min(tile_h, max_height)
                    slice_arr = arr[:allowed, :, :].copy()
                    raw_chunks.append((slice_arr, 0, False))
                    prev_doc_bottom = y_px + allowed
                    total_out_h += allowed
                    rolling_tail = slice_arr
                    rolling_bottom_doc = prev_doc_bottom
                    continue

                if y_px < prev_doc_bottom:
                    # Overlapping captures: check subtle ±search_window pixel alignment against tail
                    aligned_y = y_px
                    if rolling_tail is not None and rolling_tail.shape[0] > 48:
                        tail_len = rolling_tail.shape[0]
                        pseudo_expected = tail_len - (prev_doc_bottom - y_px)
                        if 0 <= pseudo_expected < tail_len - 20:
                            aligned_rel = _refine_overlap_offset(
                                rolling_tail,
                                arr,
                                pseudo_expected,
                                tail_len,
                                search_window=max(overlap_search_window, 8),
                            )
                            aligned_y = prev_doc_bottom - (tail_len - aligned_rel)

                    crop_top = max(0, prev_doc_bottom - aligned_y)
                    if crop_top >= tile_h:
                        continue
                    slice_arr = arr[crop_top:, :, :]
                    avail = min(slice_arr.shape[0], max_height - total_out_h)
                    if avail <= 0:
                        is_partial = True
                        break
                    slice_arr = slice_arr[:avail, :, :].copy()
                    raw_chunks.append((slice_arr, 0, False))
                    prev_doc_bottom = max(prev_doc_bottom, aligned_y + crop_top + avail)
                    total_out_h += avail
                    rolling_tail = slice_arr if slice_arr.shape[0] >= 120 else np.vstack([rolling_tail[-200:], slice_arr])
                    rolling_bottom_doc = prev_doc_bottom
                else:
                    # Handle manual scrollbar jump without inserting blank white void
                    gap_px = y_px - prev_doc_bottom
                    divider_h = 4 if gap_px > 6 else 0
                    if divider_h > 0:
                        gap_jumps += 1
                    avail = min(arr.shape[0], max_height - total_out_h - divider_h)
                    if avail <= 0:
                        is_partial = True
                        break
                    slice_arr = arr[:avail, :, :].copy()
                    raw_chunks.append((slice_arr, divider_h, divider_h > 0))
                    total_out_h += divider_h + avail
                    prev_doc_bottom = y_px + avail
                    rolling_tail = slice_arr
                    rolling_bottom_doc = prev_doc_bottom

            if gap_jumps > 0:
                partial_reasons.append(
                    f"Manual scrollbar jump skipped {gap_jumps} middle section(s); compacted cleanly without blank space."
                )

            final_height = max(1, total_out_h)
            canvas = np.full((final_height, max_w, 3), 255, dtype=np.uint8)
            cursor = 0
            for chunk_arr, div_h, has_gap in raw_chunks:
                if div_h > 0:
                    canvas[cursor : cursor + div_h, :max_w] = (51, 65, 85)
                    cursor += div_h
                ch, cw = chunk_arr.shape[:2]
                canvas[cursor : cursor + ch, : min(max_w, cw)] = chunk_arr[:, : min(max_w, cw)]
                cursor += ch
            raw_chunks.clear()

        stitched = Image.fromarray(canvas, mode="RGB")
        buf = BytesIO()
        norm_fmt = "JPG" if output_format.upper() in {"JPG", "JPEG"} else "PNG"
        if norm_fmt == "JPG":
            stitched.save(buf, format="JPEG", quality=max(10, min(100, quality)), optimize=True)
        else:
            stitched.save(buf, format="PNG", optimize=True)

        return buf.getvalue(), max_w, final_height, is_partial, " ".join(partial_reasons)
    finally:
        decoded_tiles.clear()


def stitch_manual_tiles(
    tiles: list[CapturedTile],
    *,
    max_height: int = 160000,
    output_format: str = "PNG",
    quality: int = 92,
) -> tuple[bytes, int, int, bool, str]:
    """Convenience entrypoint for interactive manual scroll/drag tile stitching."""
    return stitch_tiles(
        tiles,
        max_height=max_height,
        output_format=output_format,
        quality=quality,
        allow_unordered=True,
        compact_gaps=True,
        overlap_search_window=8,
    )
