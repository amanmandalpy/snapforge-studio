"""
Playwright + Chromium capture engine and Intelligent Automatic Scroll & Stitch engine.

Playwright's sync API manages an internal asyncio event loop on its executing thread.
To prevent Django SynchronousOnlyOperation errors and keep ORM transactions cleanly
on the coordinator thread, Playwright runs on a dedicated worker thread and streams
progress updates via a thread-safe queue while honoring pause/cancel events.
"""

from __future__ import annotations

import logging
import queue
import threading
import time
from io import BytesIO
from typing import Callable

from django.conf import settings
from django.utils import timezone
from PIL import Image
from playwright.sync_api import (
    Error as PlaywrightError,
    TimeoutError as PlaywrightTimeoutError,
    sync_playwright,
)

from apps.core.security import SSRFProtectionError, validate_browser_subresource_url, validate_target_url
from apps.screenshots.models import CaptureJob
from apps.screenshots.services import save_screenshot_from_bytes

from .dom_helpers import (
    DETECT_SCROLL_TARGET_JS,
    FIND_CLEAN_CUT_BOUNDARY_JS,
    FREEZE_STICKY_HEADERS_JS,
    PREPARE_PAGE_JS,
    RESTORE_SCROLL_TARGET_JS,
    RESTORE_STICKY_HEADERS_JS,
    SCROLL_TO_JS,
    TRIGGER_LAZY_ASSETS_IN_VIEW_JS,
)
from .paginator import (
    allocate_capture_folder,
    build_contact_sheet_preview,
    detect_background_color,
    paginate_image_bytes_to_folder,
    save_single_page_png,
    update_manifest_screenshot_id,
    write_capture_manifest,
)
from .stitcher import CapturedTile, stitch_tiles

logger = logging.getLogger(__name__)


class CaptureCancelledError(Exception):
    """Raised when a user cancels an active CaptureJob."""


def _update_job(job: CaptureJob, **fields) -> None:
    fields["updated_at"] = timezone.now()
    for key, val in fields.items():
        setattr(job, key, val)
    CaptureJob.objects.filter(pk=job.pk).update(**fields)


def _build_user_agent(preset: str) -> str:
    if preset == "mobile":
        return (
            "Mozilla/5.0 (iPhone; CPU iPhone OS 17_5 like Mac OS X) "
            "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.5 Mobile/15E148 Safari/604.1"
        )
    if preset == "tablet":
        return (
            "Mozilla/5.0 (iPad; CPU OS 17_5 like Mac OS X) "
            "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.5 Mobile/15E148 Safari/604.1"
        )
    return (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/134.0.0.0 Safari/537.36"
    )


def _friendly_playwright_error(exc: Exception) -> str:
    msg = str(exc)
    lower = msg.lower()
    if "err_name_not_resolved" in lower:
        return "The website domain could not be resolved (DNS lookup failed). Please check the URL."
    if "err_connection_refused" in lower:
        return "The target server refused the connection."
    if "err_connection_timed_out" in lower or "timeout" in lower:
        return "The website took too long to respond and timed out."
    if "err_ssl" in lower or "cert" in lower:
        return "SSL/TLS certificate verification failed for the target website."
    if "403" in lower or "forbidden" in lower or "captcha" in lower:
        return "The website blocked automated browser access."
    return f"Unable to capture webpage: {msg[:300]}"


def _wait_if_paused(
    run_event: threading.Event,
    cancel_event: threading.Event,
    progress_q: queue.Queue,
) -> float:
    """Block cleanly while paused, returning total paused duration in seconds."""
    if cancel_event.is_set():
        raise CaptureCancelledError("Capture cancelled by user.")
    if run_event.is_set():
        return 0.0

    progress_q.put({
        "type": "progress",
        "status": "paused",
        "status_message": "Capture paused. Click Resume to continue.",
    })
    t0 = time.monotonic()
    while not run_event.is_set():
        if cancel_event.is_set():
            raise CaptureCancelledError("Capture cancelled by user.")
        time.sleep(0.1)
    return time.monotonic() - t0


_CHROMIUM_LAUNCH_ARGS = [
    "--no-sandbox",
    "--disable-dev-shm-usage",
    "--disable-gpu-sandbox",
    "--disable-extensions",
    "--disable-background-networking",
    "--force-webrtc-ip-handling-policy=disable_non_proxied_udp",
    "--no-first-run",
]


def _create_secure_browser_context(
    playwright_instance,
    *,
    viewport_width: int,
    viewport_height: int,
    preset: str = "desktop",
    device_scale_factor: int = 1,
    skip_ssrf: bool = False,
):
    """Launch sandboxed Chromium and attach SSRF request interception."""
    browser = playwright_instance.chromium.launch(headless=True, args=_CHROMIUM_LAUNCH_ARGS)
    dpr = max(1, min(3, int(device_scale_factor or 1)))
    context = browser.new_context(
        viewport={"width": viewport_width, "height": viewport_height},
        user_agent=_build_user_agent(preset),
        device_scale_factor=dpr,
        is_mobile=(preset == "mobile"),
        has_touch=(preset in {"mobile", "tablet"}),
        ignore_https_errors=False,
        accept_downloads=False,
    )
    context.grant_permissions([])
    if not skip_ssrf:
        def ssrf_route_handler(route):
            req_url = route.request.url
            if not validate_browser_subresource_url(req_url):
                logger.warning("SSRF blocked subresource request: %s", req_url)
                route.abort("blockedbyclient")
                return
            route.continue_()

        context.route("**/*", ssrf_route_handler)
    return browser, context


def _playwright_worker(
    *,
    job_cfg: dict,
    validated_url: str,
    run_event: threading.Event,
    cancel_event: threading.Event,
    progress_q: queue.Queue,
    context_hook: Callable | None,
    skip_ssrf_for_hook: bool,
) -> None:
    """Runs strictly on a dedicated thread without touching Django ORM."""
    active_start = time.monotonic()
    total_paused_time = 0.0

    try:
        total_paused_time += _wait_if_paused(run_event, cancel_event, progress_q)
        progress_q.put({
            "type": "progress",
            "status": "loading",
            "progress_percent": 12,
            "status_message": "Launching Chromium and loading page...",
        })

        with sync_playwright() as p:
            browser, context = _create_secure_browser_context(
                p,
                viewport_width=job_cfg["viewport_width"],
                viewport_height=job_cfg["viewport_height"],
                preset=job_cfg["viewport_preset"],
                device_scale_factor=job_cfg.get("device_scale_factor", 1),
                skip_ssrf=skip_ssrf_for_hook,
            )
            try:
                if context_hook is not None:
                    context_hook(context)

                page = context.new_page()
                timeout_ms = job_cfg["timeout_ms"]
                page.set_default_timeout(timeout_ms)

                page.goto(validated_url, wait_until="domcontentloaded", timeout=timeout_ms)

                if not skip_ssrf_for_hook and page.url:
                    validate_target_url(page.url)

                try:
                    page.wait_for_load_state("networkidle", timeout=min(10000, timeout_ms // 2))
                except PlaywrightTimeoutError:
                    logger.debug("Network idle timeout reached cleanly for %s", validated_url)

                total_paused_time += _wait_if_paused(run_event, cancel_event, progress_q)
                progress_q.put({
                    "type": "progress",
                    "status": "waiting_assets",
                    "progress_percent": 22,
                    "status_message": "Waiting for web fonts and initial images...",
                })

                page.evaluate(PREPARE_PAGE_JS)
                if job_cfg["wait_for_lazy_images"]:
                    page.evaluate(TRIGGER_LAZY_ASSETS_IN_VIEW_JS, 3000)

                metrics = page.evaluate(DETECT_SCROLL_TARGET_JS)
                scroll_mode = metrics["mode"]
                total_h = int(metrics["scrollHeight"])
                client_h = max(100, int(metrics["clientHeight"]))
                orig_scroll_y = int(metrics.get("origScrollY") or 0)

                progress_q.put({
                    "type": "progress",
                    "total_page_height": total_h,
                    "current_scroll_y": int(metrics.get("scrollY") or 0),
                })

                use_paginated_scroll = job_cfg["capture_mode"] == "paginated_scroll"
                use_native_fullpage = not use_paginated_scroll and (
                    job_cfg["capture_mode"] == "full_page"
                    or (
                        job_cfg["capture_mode"] == "auto"
                        and scroll_mode == "window"
                        and total_h <= job_cfg["fullpage_threshold_px"]
                    )
                )

                raw_image_bytes: bytes | None = None
                is_partial = False
                partial_reason = ""
                capture_type_used = "full_page"
                tiles_count = 0
                capture_folder = ""
                pages_total = 0

                if use_paginated_scroll:
                    capture_type_used = "paginated_scroll"
                    (
                        raw_image_bytes,
                        capture_folder,
                        pages_total,
                        total_h,
                        is_partial,
                        partial_reason,
                    ) = _run_paginated_scroll_capture(
                        job_cfg=job_cfg,
                        page=page,
                        metrics=metrics,
                        validated_url=validated_url,
                        active_start=active_start,
                        total_paused_time=total_paused_time,
                        run_event=run_event,
                        cancel_event=cancel_event,
                        progress_q=progress_q,
                    )
                    tiles_count = pages_total
                else:
                    if use_native_fullpage:
                        if job_cfg["wait_for_lazy_images"] and total_h > client_h:
                            progress_q.put({
                                "type": "progress",
                                "status": "waiting_assets",
                                "progress_percent": 35,
                                "status_message": "Triggering lazy-loaded images before full-page capture...",
                            })
                            sweep_y = 0
                            sweep_step = max(300, int(client_h * 0.9))
                            sweep_cap = min(total_h, job_cfg["max_scroll_px"])
                            while sweep_y < sweep_cap:
                                total_paused_time += _wait_if_paused(run_event, cancel_event, progress_q)
                                sweep_y = min(sweep_y + sweep_step, sweep_cap)
                                res = page.evaluate(SCROLL_TO_JS, {"mode": "window", "y": sweep_y})
                                total_h = max(total_h, int(res["scrollHeight"]))
                                page.wait_for_timeout(100)
                                page.evaluate(TRIGGER_LAZY_ASSETS_IN_VIEW_JS, 1200)
                            page.evaluate(SCROLL_TO_JS, {"mode": "window", "y": 0})
                            page.wait_for_timeout(120)

                        total_paused_time += _wait_if_paused(run_event, cancel_event, progress_q)
                        progress_q.put({
                            "type": "progress",
                            "status": "saving",
                            "progress_percent": 78,
                            "total_page_height": total_h,
                            "captured_height": total_h,
                            "status_message": "Capturing full webpage via Playwright...",
                        })
                        try:
                            raw_image_bytes = page.screenshot(full_page=True, type="png")
                        except PlaywrightError as fp_err:
                            logger.warning("Playwright full_page fallback to scroll_stitch (%s)", fp_err)
                            use_native_fullpage = False

                    if not use_native_fullpage:
                        capture_type_used = "scroll_stitch"
                        raw_image_bytes, _, _, is_partial, partial_reason, tiles_count = _run_scroll_and_stitch(
                            job_cfg=job_cfg,
                            page=page,
                            metrics=metrics,
                            active_start=active_start,
                            total_paused_time=total_paused_time,
                            run_event=run_event,
                            cancel_event=cancel_event,
                            progress_q=progress_q,
                        )

                    if raw_image_bytes:
                        capture_folder, manifest = paginate_image_bytes_to_folder(
                            raw_image_bytes,
                            source_url=page.url or validated_url,
                            capture_type=capture_type_used,
                            capture_mode=job_cfg["capture_mode"],
                            device_scale_factor=job_cfg.get("device_scale_factor", 1),
                            viewport_width=job_cfg["viewport_width"],
                            viewport_height=job_cfg["viewport_height"],
                            scroll_container_mode=scroll_mode,
                            is_partial=is_partial,
                            partial_reason=partial_reason,
                        )
                        pages_total = manifest["total_pages"]

                total_paused_time += _wait_if_paused(run_event, cancel_event, progress_q)
                page_title = ""
                try:
                    page_title = (page.title() or "")[:200]
                except Exception:
                    pass

                progress_q.put({
                    "type": "done",
                    "raw_image_bytes": raw_image_bytes,
                    "capture_type_used": capture_type_used,
                    "capture_folder": capture_folder,
                    "total_pages": pages_total,
                    "device_scale_factor": job_cfg.get("device_scale_factor", 1),
                    "is_partial": is_partial,
                    "partial_reason": partial_reason,
                    "tiles_captured": tiles_count,
                    "total_page_height": total_h,
                    "final_url": page.url or validated_url,
                    "page_title": page_title,
                })
            finally:
                try:
                    page.evaluate(RESTORE_STICKY_HEADERS_JS)
                    page.evaluate(RESTORE_SCROLL_TARGET_JS, {"mode": scroll_mode, "y": orig_scroll_y})
                except Exception:
                    pass
                browser.close()

    except CaptureCancelledError:
        progress_q.put({"type": "cancelled"})
    except SSRFProtectionError as exc:
        progress_q.put({
            "type": "failed",
            "status_message": "Blocked unsafe redirect or resource.",
            "error_message": str(exc),
        })
    except (PlaywrightTimeoutError, PlaywrightError) as exc:
        logger.warning("Playwright failure for %s: %s", validated_url, exc)
        progress_q.put({
            "type": "failed",
            "status_message": "Capture failed.",
            "error_message": _friendly_playwright_error(exc),
        })
    except Exception as exc:
        logger.exception("Unexpected error in Playwright worker", exc_info=exc)
        safe_msg = (
            f"Capture engine encountered an error: {str(exc)[:300]}"
            if getattr(settings, "DEBUG", False)
            else "Capture failed due to an unexpected page rendering error. Verify the URL and retry."
        )
        progress_q.put({
            "type": "failed",
            "status_message": "Unexpected error during capture.",
            "error_message": safe_msg,
        })


def _run_paginated_scroll_capture(
    *,
    job_cfg: dict,
    page,
    metrics: dict,
    validated_url: str,
    active_start: float,
    total_paused_time: float,
    run_event: threading.Event,
    cancel_event: threading.Event,
    progress_q: queue.Queue,
) -> tuple[bytes, str, int, int, bool, str]:
    """
    Intelligent sequential auto-scroll & zero-overlap card-boundary pagination engine.

    Streams Page_001.png .. Page_NNN.png straight into Screenshots/Capture_XXX/ while
    keeping memory footprint constant O(1) across 1, 5, 11, 50, or 100+ pages.
    """
    mode = metrics["mode"]
    client_h = max(100, int(metrics["clientHeight"]))
    total_h = max(client_h, int(metrics["scrollHeight"]))
    dpr = float(metrics.get("dpr") or job_cfg.get("device_scale_factor") or 1.0)

    folder_name, folder_path = allocate_capture_folder()
    progress_q.put({
        "type": "progress",
        "capture_folder": folder_name,
        "status_message": f"Initialized {folder_name} for sequential capture...",
    })

    page.evaluate(SCROLL_TO_JS, {"mode": mode, "y": 0})
    page.wait_for_timeout(120)
    if job_cfg["wait_for_lazy_images"]:
        page.evaluate(TRIGGER_LAZY_ASSETS_IN_VIEW_JS, 1800)

    max_scroll = int(job_cfg["max_scroll_px"])
    max_pages = max(1, int(job_cfg.get("max_pages") or getattr(settings, "CAPTURE_MAX_PAGES", 250)))
    max_duration = int(job_cfg["max_duration_sec"])
    max_preview_h = int(job_cfg["max_image_height"])

    def capture_raw_png() -> bytes:
        if mode == "element":
            target = page.locator('[data-snapforge-scroll-target="1"]')
            return target.screenshot(type="png")
        return page.screenshot(full_page=False, type="png")

    pages_meta: list[dict] = []
    is_partial = False
    partial_reason = ""
    sticky_frozen = False

    captured_bottom_css = 0
    actual_scroll_y = 0
    prev_actual_scroll_y = -1
    stagnant_count = 0

    target_w_px: int | None = None
    target_h_px: int | None = None
    bg_color = (15, 23, 42)

    while True:
        total_paused_time += _wait_if_paused(run_event, cancel_event, progress_q)
        active_elapsed = (time.monotonic() - active_start) - total_paused_time
        if active_elapsed >= max_duration:
            is_partial = True
            partial_reason = f"Reached maximum capture duration ({max_duration}s) at page {len(pages_meta)}."
            break

        if len(pages_meta) >= max_pages:
            is_partial = True
            partial_reason = f"Reached maximum page guardrail ({max_pages} pages); content continues to {total_h}px."
            break

        if captured_bottom_css >= max_scroll and captured_bottom_css < total_h - 2:
            is_partial = True
            partial_reason = f"Reached maximum scroll distance ({max_scroll}px); content continues to {total_h}px."
            break

        raw_png = capture_raw_png()
        with Image.open(BytesIO(raw_png)) as pil_frame:
            rgb_frame = pil_frame.convert("RGB")
            fw, fh = rgb_frame.size

            if target_w_px is None:
                target_w_px = fw
                target_h_px = fh
                bg_color = detect_background_color(rgb_frame)

            overlap_top_css = max(0, captured_bottom_css - actual_scroll_y)
            if overlap_top_css >= client_h - 4:
                break

            visible_doc_bottom = min(total_h, actual_scroll_y + client_h)
            remaining_total_css = total_h - captured_bottom_css
            is_at_document_end = visible_doc_bottom >= total_h - 1

            if is_at_document_end or remaining_total_css <= client_h - overlap_top_css:
                cut_rel_y = min(client_h, max(overlap_top_css + 1, total_h - actual_scroll_y))
            else:
                min_vis = max(
                    overlap_top_css + max(60, int((client_h - overlap_top_css) * 0.42)),
                    overlap_top_css + 40,
                )
                min_vis = min(client_h, min_vis)
                boundary = page.evaluate(
                    FIND_CLEAN_CUT_BOUNDARY_JS,
                    {
                        "mode": mode,
                        "maxVisibleHeight": client_h,
                        "minVisibleHeight": min_vis,
                    },
                )
                cut_rel_y = int(boundary.get("cutRelY") or client_h)
                if cut_rel_y <= overlap_top_css:
                    cut_rel_y = client_h

            crop_top_px = min(fh - 1, max(0, int(round(overlap_top_css * dpr))))
            crop_bot_px = min(fh, max(crop_top_px + 1, int(round(cut_rel_y * dpr))))
            cropped = rgb_frame.crop((0, crop_top_px, fw, crop_bot_px))

            next_doc_bottom_css = min(total_h, actual_scroll_y + cut_rel_y)
            page_num = len(pages_meta) + 1
            page_meta = save_single_page_png(
                folder_path,
                page_num,
                cropped,
                scroll_y_start=max(actual_scroll_y, captured_bottom_css),
                scroll_y_end=next_doc_bottom_css,
                target_w=target_w_px,
                target_h=target_h_px,
                bg_color=bg_color,
            )
            pages_meta.append(page_meta)
            captured_bottom_css = next_doc_bottom_css

        if not sticky_frozen and job_cfg["hide_sticky_headers"]:
            page.evaluate(FREEZE_STICKY_HEADERS_JS)
            sticky_frozen = True

        pct = min(88, 22 + int((captured_bottom_css / max(1, min(total_h, max_scroll))) * 64))
        progress_q.put({
            "type": "progress",
            "status": "scrolling",
            "progress_percent": pct,
            "current_scroll_y": actual_scroll_y,
            "total_page_height": total_h,
            "captured_height": captured_bottom_css,
            "tiles_captured": len(pages_meta),
            "current_page": len(pages_meta),
            "total_pages": len(pages_meta),
            "capture_folder": folder_name,
            "status_message": f"Capturing Page {len(pages_meta)} ({captured_bottom_css} / {total_h} px)...",
        })

        # Check end of document + brief dynamic lazy content check
        if captured_bottom_css >= total_h - 1:
            page.wait_for_timeout(240)
            check = page.evaluate(SCROLL_TO_JS, {"mode": mode, "y": actual_scroll_y})
            new_h = int(check["scrollHeight"])
            if new_h <= total_h + 4:
                break
            total_h = new_h

        if captured_bottom_css >= max_scroll:
            is_partial = True
            partial_reason = f"Reached max scroll distance ({max_scroll}px); page continues to {total_h}px."
            break

        # Scroll directly to captured_bottom_css so Page K+1 starts cleanly where Page K ended!
        next_scroll_y = min(captured_bottom_css, max_scroll)
        scroll_res = page.evaluate(SCROLL_TO_JS, {"mode": mode, "y": next_scroll_y})
        new_scroll_y = int(scroll_res["scrollY"])
        total_h = max(total_h, int(scroll_res["scrollHeight"]))
        client_h = max(100, int(scroll_res["clientHeight"]))

        if job_cfg["scroll_delay_ms"] > 0:
            page.wait_for_timeout(job_cfg["scroll_delay_ms"])
        if job_cfg["wait_for_lazy_images"]:
            page.evaluate(TRIGGER_LAZY_ASSETS_IN_VIEW_JS, 1600)

        # Clamped at bottom: check whether unseen pixels [captured_bottom_css .. total_h) fit in viewport
        has_unseen_in_view = (new_scroll_y + client_h) > (captured_bottom_css + 2)
        if new_scroll_y <= prev_actual_scroll_y and not has_unseen_in_view:
            stagnant_count += 1
            if stagnant_count >= 2:
                break
        else:
            stagnant_count = 0

        prev_actual_scroll_y = actual_scroll_y
        actual_scroll_y = new_scroll_y

    progress_q.put({
        "type": "progress",
        "status": "saving",
        "progress_percent": 92,
        "current_page": len(pages_meta),
        "total_pages": len(pages_meta),
        "capture_folder": folder_name,
        "status_message": f"Writing manifest and preview for {len(pages_meta)} pages in {folder_name}...",
    })

    write_capture_manifest(
        folder_path,
        folder_name=folder_name,
        pages_meta=pages_meta,
        source_url=validated_url,
        capture_type="paginated_scroll",
        capture_mode=job_cfg["capture_mode"],
        device_scale_factor=int(round(dpr)),
        viewport_width=job_cfg["viewport_width"],
        viewport_height=job_cfg["viewport_height"],
        scroll_container_mode=mode,
        total_captured_height=captured_bottom_css,
        page_width=target_w_px or job_cfg["viewport_width"],
        page_height=target_h_px or client_h,
        is_partial=is_partial,
        partial_reason=partial_reason,
    )

    # Build a crisp preview image within safe memory/dimension bounds (never drops saved Page_NNN.png files)
    preview_bytes = b""
    total_content_px = sum(m.get("content_height", m["height"]) for m in pages_meta)
    if len(pages_meta) == 1:
        preview_bytes = (folder_path / pages_meta[0]["filename"]).read_bytes()
    elif total_content_px <= max_preview_h and (target_w_px or 0) <= 4200 and len(pages_meta) <= 20:
        canvas = Image.new("RGB", (target_w_px, max(1, total_content_px)), bg_color)
        cursor_y = 0
        for m in pages_meta:
            ch = m.get("content_height", m["height"])
            with Image.open(folder_path / m["filename"]) as p_img:
                canvas.paste(p_img.convert("RGB").crop((0, 0, target_w_px, ch)), (0, cursor_y))
            cursor_y += ch
        pbuf = BytesIO()
        canvas.save(pbuf, format="PNG", optimize=True)
        preview_bytes = pbuf.getvalue()
    else:
        sheet_bytes = build_contact_sheet_preview(folder_name, max_thumbs=16, thumb_width=640)
        preview_bytes = sheet_bytes or (folder_path / pages_meta[0]["filename"]).read_bytes()

    return preview_bytes, folder_name, len(pages_meta), total_h, is_partial, partial_reason


def _run_scroll_and_stitch(
    *,
    job_cfg: dict,
    page,
    metrics: dict,
    active_start: float,
    total_paused_time: float,
    run_event: threading.Event,
    cancel_event: threading.Event,
    progress_q: queue.Queue,
) -> tuple[bytes, int, int, bool, str, int]:
    """Scroll step-by-step from top to bottom, capture tiles, and stitch cleanly."""
    mode = metrics["mode"]
    client_h = max(100, int(metrics["clientHeight"]))
    total_h = max(client_h, int(metrics["scrollHeight"]))
    dpr = float(metrics.get("dpr") or 1.0)

    page.evaluate(SCROLL_TO_JS, {"mode": mode, "y": 0})
    page.wait_for_timeout(120)
    if job_cfg["wait_for_lazy_images"]:
        page.evaluate(TRIGGER_LAZY_ASSETS_IN_VIEW_JS, 1800)

    step_px = job_cfg["scroll_step_px"] if job_cfg["scroll_step_px"] > 0 else max(180, int(client_h * 0.88))
    max_scroll = min(job_cfg["max_scroll_px"], job_cfg["max_image_height"])
    max_height = job_cfg["max_image_height"]

    tiles: list[CapturedTile] = []
    is_partial = False
    partial_reason = ""
    sticky_frozen = False

    def capture_current_slice() -> bytes:
        if mode == "element":
            target = page.locator('[data-snapforge-scroll-target="1"]')
            return target.screenshot(type="png")
        return page.screenshot(full_page=False, type="png")

    current_y = 0
    stagnant_count = 0

    while True:
        total_paused_time += _wait_if_paused(run_event, cancel_event, progress_q)
        active_elapsed = (time.monotonic() - active_start) - total_paused_time
        if active_elapsed >= job_cfg["max_duration_sec"]:
            is_partial = True
            partial_reason = (
                f"Reached maximum capture duration ({job_cfg['max_duration_sec']}s) at scroll y={current_y}px."
            )
            break

        tile_bytes = capture_current_slice()
        tiles.append(
            CapturedTile(
                image_bytes=tile_bytes,
                scroll_y=current_y,
                viewport_height=client_h,
                total_height=total_h,
                dpr=dpr,
            )
        )

        if not sticky_frozen and job_cfg["hide_sticky_headers"]:
            page.evaluate(FREEZE_STICKY_HEADERS_JS)
            sticky_frozen = True

        captured_bottom = min(total_h, current_y + client_h)
        pct = min(84, 25 + int((captured_bottom / max(1, min(total_h, max_scroll))) * 58))
        progress_q.put({
            "type": "progress",
            "status": "scrolling",
            "progress_percent": pct,
            "current_scroll_y": current_y,
            "total_page_height": total_h,
            "captured_height": captured_bottom,
            "tiles_captured": len(tiles),
            "status_message": f"Scrolling & capturing ({captured_bottom} / {total_h} px, {len(tiles)} sections)...",
        })

        if current_y + client_h >= total_h - 2:
            page.wait_for_timeout(300)
            check = page.evaluate(SCROLL_TO_JS, {"mode": mode, "y": current_y})
            new_h = int(check["scrollHeight"])
            if new_h <= total_h + 4:
                break
            total_h = new_h

        if current_y >= max_scroll or current_y + client_h >= max_height:
            is_partial = True
            partial_reason = (
                f"Reached max scroll distance limit ({max_scroll}px); page continues to {total_h}px."
            )
            break

        next_target_y = min(current_y + step_px, max(0, total_h - client_h), max_scroll)
        if next_target_y <= current_y:
            next_target_y = min(current_y + step_px, max_scroll)

        scroll_res = page.evaluate(SCROLL_TO_JS, {"mode": mode, "y": next_target_y})
        actual_y = int(scroll_res["scrollY"])
        total_h = max(total_h, int(scroll_res["scrollHeight"]))
        client_h = max(100, int(scroll_res["clientHeight"]))

        if job_cfg["scroll_delay_ms"] > 0:
            page.wait_for_timeout(job_cfg["scroll_delay_ms"])
        if job_cfg["wait_for_lazy_images"]:
            page.evaluate(TRIGGER_LAZY_ASSETS_IN_VIEW_JS, 1800)

        if actual_y <= current_y:
            stagnant_count += 1
            if stagnant_count >= 2:
                break
        else:
            stagnant_count = 0
            current_y = actual_y

    progress_q.put({
        "type": "progress",
        "status": "stitching",
        "progress_percent": 88,
        "tiles_captured": len(tiles),
        "status_message": f"Stitching {len(tiles)} captured sections seamlessly...",
    })

    stitched_bytes, final_w, final_h, stitch_partial, stitch_reason = stitch_tiles(
        tiles,
        max_height=max_height,
        output_format="PNG",
    )

    if stitch_partial and not is_partial:
        is_partial = True
        partial_reason = stitch_reason

    return stitched_bytes, final_w, final_h, is_partial, partial_reason, len(tiles)


def execute_capture_job(
    job_id: str,
    *,
    context_hook: Callable | None = None,
    skip_ssrf_for_hook: bool = False,
) -> CaptureJob:
    """
    Execute a CaptureJob end-to-end using Playwright + Chromium.

    Coordinates database state updates and pause/cancel polling on the caller thread
    while running Playwright on a clean dedicated thread.
    """
    job = CaptureJob.objects.select_related("user").get(pk=job_id)

    if job.control_signal == "cancel":
        _update_job(
            job,
            status="cancelled",
            status_message="Capture cancelled before starting.",
            finished_at=timezone.now(),
        )
        return job

    _update_job(
        job,
        status="validating",
        progress_percent=5,
        status_message="Validating URL and security rules...",
        started_at=timezone.now(),
    )

    try:
        validated_url = job.target_url if skip_ssrf_for_hook else validate_target_url(job.target_url)
    except SSRFProtectionError as exc:
        _update_job(
            job,
            status="failed",
            progress_percent=0,
            status_message="Blocked by security policy.",
            error_message=str(exc),
            finished_at=timezone.now(),
        )
        return job

    job_cfg = {
        "viewport_width": job.viewport_width,
        "viewport_height": job.viewport_height,
        "viewport_preset": job.viewport_preset,
        "device_scale_factor": getattr(job, "device_scale_factor", 1) or 1,
        "capture_mode": job.capture_mode,
        "wait_for_lazy_images": job.wait_for_lazy_images,
        "hide_sticky_headers": job.hide_sticky_headers,
        "scroll_step_px": job.scroll_step_px,
        "scroll_delay_ms": job.scroll_delay_ms,
        "max_scroll_px": job.max_scroll_px,
        "max_duration_sec": job.max_duration_sec,
        "max_pages": getattr(job, "max_pages", 250) or 250,
        "timeout_ms": getattr(settings, "CAPTURE_DEFAULT_TIMEOUT_MS", 30000),
        "fullpage_threshold_px": getattr(settings, "CAPTURE_PLAYWRIGHT_FULLPAGE_THRESHOLD_PX", 14000),
        "max_image_height": getattr(settings, "CAPTURE_MAX_IMAGE_HEIGHT", 40000),
    }

    run_event = threading.Event()
    if job.control_signal != "pause":
        run_event.set()
    cancel_event = threading.Event()
    progress_q: queue.Queue = queue.Queue()

    worker = threading.Thread(
        target=_playwright_worker,
        kwargs={
            "job_cfg": job_cfg,
            "validated_url": validated_url,
            "run_event": run_event,
            "cancel_event": cancel_event,
            "progress_q": progress_q,
            "context_hook": context_hook,
            "skip_ssrf_for_hook": skip_ssrf_for_hook,
        },
        daemon=True,
    )
    worker.start()

    while worker.is_alive() or not progress_q.empty():
        # Drain all pending progress events
        while True:
            try:
                evt = progress_q.get_nowait()
            except queue.Empty:
                break

            etype = evt.get("type")
            if etype == "progress":
                fields = {k: v for k, v in evt.items() if k != "type"}
                if fields:
                    _update_job(job, **fields)
            elif etype == "cancelled":
                _update_job(
                    job,
                    status="cancelled",
                    status_message="Capture was cancelled by user.",
                    finished_at=timezone.now(),
                )
            elif etype == "failed":
                _update_job(
                    job,
                    status="failed",
                    status_message=evt.get("status_message", "Capture failed."),
                    error_message=evt.get("error_message", "Unknown capture error."),
                    finished_at=timezone.now(),
                )
            elif etype == "done":
                _update_job(
                    job,
                    status="saving",
                    progress_percent=94,
                    status_message="Optimizing screenshot and generating thumbnail...",
                )
                capture_folder = evt.get("capture_folder", "")
                total_pages = int(evt.get("total_pages") or 0)
                screenshot = save_screenshot_from_bytes(
                    user=job.user,
                    raw_bytes=evt["raw_image_bytes"],
                    image_format=job.image_format,
                    quality=job.quality,
                    source_url=evt["final_url"],
                    capture_type=evt["capture_type_used"],
                    viewport_preset=job.viewport_preset,
                    viewport_width=job.viewport_width,
                    viewport_height=job.viewport_height,
                    is_partial=evt["is_partial"],
                    partial_reason=evt["partial_reason"],
                    metadata={
                        "page_title": evt["page_title"],
                        "job_id": str(job.id),
                        "tiles_captured": evt["tiles_captured"],
                        "total_page_height": evt["total_page_height"],
                        "capture_folder": capture_folder,
                        "total_pages": total_pages,
                        "device_scale_factor": evt.get("device_scale_factor", 1),
                    },
                )
                if capture_folder:
                    screenshot.capture_folder = capture_folder
                    screenshot.save(update_fields=["capture_folder", "updated_at"])
                    update_manifest_screenshot_id(capture_folder, str(screenshot.id))

                final_status = "partial" if evt["is_partial"] else "completed"
                final_msg = (
                    f"Captured partial screenshot ({total_pages} pages in {capture_folder}): {evt['partial_reason']}"
                    if evt["is_partial"]
                    else f"Captured {total_pages or 1} crisp page(s) in Screenshots/{capture_folder}."
                )
                _update_job(
                    job,
                    screenshot=screenshot,
                    status=final_status,
                    progress_percent=100,
                    is_partial=evt["is_partial"],
                    partial_reason=evt["partial_reason"],
                    status_message=final_msg,
                    captured_height=evt.get("total_page_height") or screenshot.height,
                    current_page=total_pages,
                    total_pages=total_pages,
                    capture_folder=capture_folder,
                    finished_at=timezone.now(),
                )

        # Sync control signals from DB to worker events
        sig = CaptureJob.objects.filter(pk=job.pk).values_list("control_signal", flat=True).first()
        if sig == "cancel":
            cancel_event.set()
            run_event.set()
        elif sig == "pause":
            run_event.clear()
        else:
            run_event.set()

        time.sleep(0.08)

    worker.join(timeout=5)
    job.refresh_from_db()
    return job


def capture_webpage_viewport_for_area(
    raw_url: str,
    *,
    viewport_width: int = 1440,
    viewport_height: int = 900,
    full_page: bool = False,
) -> tuple[bytes, str, int, int]:
    """
    Capture a synchronous webpage render (with full SSRF protection) so the
    user can interactively drag and crop a selected rectangular area in Mode 3.

    Returns (png_bytes, final_url, img_width, img_height).
    """
    validated_url = validate_target_url(raw_url)
    result_box: dict = {}

    def _run():
        try:
            with sync_playwright() as p:
                browser, context = _create_secure_browser_context(
                    p,
                    viewport_width=viewport_width,
                    viewport_height=viewport_height,
                    preset="desktop",
                    skip_ssrf=False,
                )
                try:
                    page = context.new_page()
                    timeout_ms = getattr(settings, "CAPTURE_DEFAULT_TIMEOUT_MS", 30000)
                    page.set_default_timeout(timeout_ms)
                    page.goto(validated_url, wait_until="domcontentloaded", timeout=timeout_ms)
                    if page.url:
                        validate_target_url(page.url)
                    try:
                        page.wait_for_load_state("networkidle", timeout=6000)
                    except PlaywrightTimeoutError:
                        pass
                    page.evaluate(PREPARE_PAGE_JS)
                    page.evaluate(TRIGGER_LAZY_ASSETS_IN_VIEW_JS, 2000)
                    png_bytes = page.screenshot(full_page=full_page, type="png")
                    result_box["png"] = png_bytes
                    result_box["url"] = page.url or validated_url
                finally:
                    browser.close()
        except Exception as exc:
            result_box["error"] = exc

    t = threading.Thread(target=_run, daemon=True)
    t.start()
    t.join(timeout=45)

    if "error" in result_box:
        err = result_box["error"]
        if isinstance(err, SSRFProtectionError):
            raise err
        raise RuntimeError(_friendly_playwright_error(err))
    if "png" not in result_box:
        raise RuntimeError("Webpage area preview timed out.")

    from io import BytesIO
    from PIL import Image

    with Image.open(BytesIO(result_box["png"])) as im:
        w, h = im.size
    return result_box["png"], result_box["url"], w, h
