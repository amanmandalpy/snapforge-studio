"""
Interactive Chrome-like Manual Scroll & Drag Screenshot Session Engine.

Runs a stateful Playwright + Chromium page on a dedicated thread so a user can:
- Click Start Capture (opens interactive viewport, detects window or nested scroller)
- Scroll with mouse wheel, drag scrollbar thumb to any position, or press PageDown/ArrowDown
- Click Capture Current View explicitly or auto-capture settled scroll views
- Pause Capture, Resume Capture, Reset Capture, Cancel Capture, or Finish Capture
- Stitch all manually captured views seamlessly without duplicates, seams, or blank voids.
"""

from __future__ import annotations

import base64
import logging
import queue
import threading
import time
import uuid
from io import BytesIO
from typing import Callable

from django.conf import settings
from PIL import Image
from playwright.sync_api import Error as PlaywrightError, TimeoutError as PlaywrightTimeoutError, sync_playwright

from apps.core.security import SSRFProtectionError, validate_target_url

from .dom_helpers import (
    DETECT_SCROLL_TARGET_JS,
    FREEZE_STICKY_HEADERS_JS,
    PREPARE_PAGE_JS,
    RESTORE_STICKY_HEADERS_JS,
    SCROLL_TO_JS,
    TRIGGER_LAZY_ASSETS_IN_VIEW_JS,
)
from .playwright_engine import _create_secure_browser_context, _friendly_playwright_error
from .stitcher import CapturedTile, stitch_manual_tiles

logger = logging.getLogger(__name__)


def _encode_preview_data_uri(png_bytes: bytes) -> str:
    """Encode a fast crisp JPEG preview data URI for responsive interactive scrolling."""
    with Image.open(BytesIO(png_bytes)) as im:
        rgb = im.convert("RGB")
        buf = BytesIO()
        rgb.save(buf, format="JPEG", quality=85)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


class ManualCaptureSession:
    """Thread-isolated live Chromium interactive scrolling session owned by a user."""

    def __init__(
        self,
        *,
        session_id: str,
        user_id: int,
        target_url: str,
        viewport_width: int = 1440,
        viewport_height: int = 900,
        viewport_preset: str = "desktop",
        device_scale_factor: int = 1,
        hide_sticky_headers: bool = True,
        wait_for_lazy_images: bool = True,
        context_hook: Callable | None = None,
        skip_ssrf: bool = False,
    ) -> None:
        self.session_id = session_id
        self.user_id = user_id
        self.target_url = target_url
        self.viewport_width = viewport_width
        self.viewport_height = viewport_height
        self.viewport_preset = viewport_preset
        self.device_scale_factor = max(1, min(2, int(device_scale_factor or 1)))
        self.hide_sticky_headers = hide_sticky_headers
        self.wait_for_lazy_images = wait_for_lazy_images
        self._context_hook = context_hook
        self._skip_ssrf = skip_ssrf

        self.created_at = time.monotonic()
        self.last_active_at = self.created_at

        self._cmd_q: queue.Queue = queue.Queue()
        self._ready_q: queue.Queue = queue.Queue()
        self._closed = threading.Event()
        self._thread = threading.Thread(
            target=self._worker_loop,
            name=f"manual-cap-{session_id[:8]}",
            daemon=True,
        )
        self._thread.start()

    def wait_until_ready(self, timeout: float = 35.0) -> dict:
        try:
            kind, payload = self._ready_q.get(timeout=timeout)
        except queue.Empty as exc:
            self.close()
            raise RuntimeError("Timed out starting interactive scroll session.") from exc
        if kind == "error":
            raise payload
        return payload

    def _dispatch(self, action: str, payload: dict | None = None, timeout: float = 30.0) -> dict:
        if self._closed.is_set():
            raise RuntimeError("Manual capture session is already closed.")
        self.last_active_at = time.monotonic()
        reply_q: queue.Queue = queue.Queue(maxsize=1)
        self._cmd_q.put((action, payload or {}, reply_q))
        try:
            kind, result = reply_q.get(timeout=timeout)
        except queue.Empty as exc:
            raise RuntimeError(f"Interactive capture operation '{action}' timed out.") from exc
        if kind == "error":
            raise result
        return result

    def scroll_to(self, target_y: int, *, auto_capture: bool = True) -> dict:
        return self._dispatch("scroll_to", {"y": int(target_y), "auto_capture": bool(auto_capture)})

    def capture_current_view(self) -> dict:
        return self._dispatch("capture_view", {})

    def control(self, action: str) -> dict:
        return self._dispatch("control", {"action": str(action).lower().strip()})

    def finish(self, *, image_format: str = "PNG", quality: int = 92) -> dict:
        return self._dispatch("finish", {"image_format": image_format, "quality": quality}, timeout=90.0)

    def close(self) -> None:
        if not self._closed.is_set():
            try:
                reply_q: queue.Queue = queue.Queue(maxsize=1)
                self._cmd_q.put(("close", {}, reply_q))
                self._thread.join(timeout=3.0)
            except Exception:
                pass
            self._closed.set()

    def _worker_loop(self) -> None:
        validated_url = (
            self.target_url if self._skip_ssrf else validate_target_url(self.target_url)
        )
        browser = None
        try:
            with sync_playwright() as p:
                browser, context = _create_secure_browser_context(
                    p,
                    viewport_width=self.viewport_width,
                    viewport_height=self.viewport_height,
                    preset=self.viewport_preset,
                    device_scale_factor=self.device_scale_factor,
                    skip_ssrf=self._skip_ssrf,
                )
                if self._context_hook is not None:
                    self._context_hook(context)

                page = context.new_page()
                timeout_ms = getattr(settings, "CAPTURE_DEFAULT_TIMEOUT_MS", 30000)
                page.set_default_timeout(timeout_ms)
                page.goto(validated_url, wait_until="domcontentloaded", timeout=timeout_ms)

                if not self._skip_ssrf and page.url:
                    validate_target_url(page.url)

                try:
                    page.wait_for_load_state("networkidle", timeout=6000)
                except PlaywrightTimeoutError:
                    pass

                page.evaluate(PREPARE_PAGE_JS)
                if self.wait_for_lazy_images:
                    page.evaluate(TRIGGER_LAZY_ASSETS_IN_VIEW_JS, 2000)

                metrics = page.evaluate(DETECT_SCROLL_TARGET_JS)
                mode = metrics["mode"]
                dpr = float(metrics.get("dpr") or self.device_scale_factor or 1.0)
                page.evaluate(SCROLL_TO_JS, {"mode": mode, "y": 0})
                page.wait_for_timeout(80)
                metrics = page.evaluate(DETECT_SCROLL_TARGET_JS)

                scroll_y = int(metrics.get("scrollY") or 0)
                client_h = max(100, int(metrics["clientHeight"]))
                scroll_h = max(client_h, int(metrics["scrollHeight"]))
                page_title = ""
                try:
                    page_title = (page.title() or "")[:200]
                except Exception:
                    pass

                tiles: list[CapturedTile] = []
                status = "capturing"
                sticky_frozen = False

                def take_slice_png() -> bytes:
                    if mode == "element":
                        return page.locator('[data-snapforge-scroll-target="1"]').screenshot(type="png")
                    return page.screenshot(full_page=False, type="png")

                first_png = take_slice_png()
                tiles.append(
                    CapturedTile(
                        image_bytes=first_png,
                        scroll_y=scroll_y,
                        viewport_height=client_h,
                        total_height=scroll_h,
                        dpr=dpr,
                    )
                )

                def state_payload(preview_png: bytes) -> dict:
                    is_at_bottom = (scroll_y + client_h) >= (scroll_h - 2)
                    max_scroll_y = max(0, scroll_h - client_h)
                    return {
                        "session_id": self.session_id,
                        "status": status,
                        "scroll_mode": mode,
                        "scroll_y": scroll_y,
                        "max_scroll_y": max_scroll_y,
                        "scroll_height": scroll_h,
                        "client_height": client_h,
                        "viewport_width": int(metrics.get("clientWidth") or self.viewport_width),
                        "viewport_height": client_h,
                        "dpr": dpr,
                        "is_at_bottom": is_at_bottom,
                        "tiles_count": len(tiles),
                        "captured_positions": [t.scroll_y for t in tiles],
                        "source_url": page.url or validated_url,
                        "page_title": page_title,
                        "preview_data": _encode_preview_data_uri(preview_png),
                    }

                self._ready_q.put(("ok", state_payload(first_png)))

                while not self._closed.is_set():
                    try:
                        action, payload, reply_q = self._cmd_q.get(timeout=0.5)
                    except queue.Empty:
                        continue

                    try:
                        if action == "close":
                            status = "cancelled"
                            reply_q.put(("ok", {"status": "cancelled"}))
                            break

                        if action == "scroll_to":
                            req_y = max(0, int(payload.get("y", 0)))
                            if not sticky_frozen and req_y > 0 and self.hide_sticky_headers:
                                page.evaluate(FREEZE_STICKY_HEADERS_JS)
                                sticky_frozen = True

                            res = page.evaluate(SCROLL_TO_JS, {"mode": mode, "y": req_y})
                            scroll_y = int(res["scrollY"])
                            scroll_h = max(scroll_h, int(res["scrollHeight"]))
                            client_h = max(100, int(res["clientHeight"]))

                            page.wait_for_timeout(50)
                            if self.wait_for_lazy_images:
                                page.evaluate(TRIGGER_LAZY_ASSETS_IN_VIEW_JS, 1000)

                            frame_png = take_slice_png()
                            if status == "capturing" and payload.get("auto_capture", True):
                                if all(abs(t.scroll_y - scroll_y) > 8 for t in tiles):
                                    tiles.append(
                                        CapturedTile(
                                            image_bytes=frame_png,
                                            scroll_y=scroll_y,
                                            viewport_height=client_h,
                                            total_height=scroll_h,
                                            dpr=dpr,
                                        )
                                    )
                            reply_q.put(("ok", state_payload(frame_png)))

                        elif action == "capture_view":
                            res = page.evaluate(SCROLL_TO_JS, {"mode": mode, "y": scroll_y})
                            scroll_y = int(res["scrollY"])
                            scroll_h = max(scroll_h, int(res["scrollHeight"]))
                            client_h = max(100, int(res["clientHeight"]))

                            if not sticky_frozen and scroll_y > 0 and self.hide_sticky_headers:
                                page.evaluate(FREEZE_STICKY_HEADERS_JS)
                                sticky_frozen = True

                            frame_png = take_slice_png()
                            new_tile = CapturedTile(
                                image_bytes=frame_png,
                                scroll_y=scroll_y,
                                viewport_height=client_h,
                                total_height=scroll_h,
                                dpr=dpr,
                            )
                            replaced = False
                            for idx_t, existing in enumerate(tiles):
                                if abs(existing.scroll_y - scroll_y) <= 4:
                                    tiles[idx_t] = new_tile
                                    replaced = True
                                    break
                            if not replaced:
                                tiles.append(new_tile)
                            reply_q.put(("ok", state_payload(frame_png)))

                        elif action == "control":
                            ctrl = payload.get("action", "")
                            if ctrl == "pause":
                                status = "paused"
                                frame_png = take_slice_png()
                                reply_q.put(("ok", state_payload(frame_png)))
                            elif ctrl == "resume":
                                status = "capturing"
                                frame_png = take_slice_png()
                                reply_q.put(("ok", state_payload(frame_png)))
                            elif ctrl == "reset":
                                status = "capturing"
                                tiles.clear()
                                if sticky_frozen:
                                    page.evaluate(RESTORE_STICKY_HEADERS_JS)
                                    sticky_frozen = False
                                page.evaluate(PREPARE_PAGE_JS)
                                res = page.evaluate(SCROLL_TO_JS, {"mode": mode, "y": 0})
                                scroll_y = int(res["scrollY"])
                                scroll_h = max(client_h, int(res["scrollHeight"]))
                                page.wait_for_timeout(60)
                                frame_png = take_slice_png()
                                tiles.append(
                                    CapturedTile(
                                        image_bytes=frame_png,
                                        scroll_y=scroll_y,
                                        viewport_height=client_h,
                                        total_height=scroll_h,
                                        dpr=dpr,
                                    )
                                )
                                reply_q.put(("ok", state_payload(frame_png)))
                            elif ctrl == "cancel":
                                status = "cancelled"
                                tiles.clear()
                                reply_q.put(("ok", {"session_id": self.session_id, "status": "cancelled"}))
                                break
                            else:
                                reply_q.put(("error", ValueError(f"Unsupported manual action '{ctrl}'.")))

                        elif action == "finish":
                            if not tiles:
                                frame_png = take_slice_png()
                                tiles.append(
                                    CapturedTile(
                                        image_bytes=frame_png,
                                        scroll_y=scroll_y,
                                        viewport_height=client_h,
                                        total_height=scroll_h,
                                        dpr=dpr,
                                    )
                                )
                            max_h = getattr(settings, "CAPTURE_MAX_IMAGE_HEIGHT", 160000)
                            out_bytes, w, h, is_partial, partial_reason = stitch_manual_tiles(
                                tiles,
                                max_height=max_h,
                                output_format=payload.get("image_format", "PNG"),
                                quality=int(payload.get("quality", 92)),
                            )
                            status = "finished"
                            reply_q.put(
                                (
                                    "ok",
                                    {
                                        "image_bytes": out_bytes,
                                        "width": w,
                                        "height": h,
                                        "is_partial": is_partial,
                                        "partial_reason": partial_reason,
                                        "tiles_count": len(tiles),
                                        "source_url": page.url or validated_url,
                                        "page_title": page_title,
                                        "scroll_mode": mode,
                                        "total_page_height": scroll_h,
                                    },
                                )
                            )
                            break

                    except Exception as cmd_exc:
                        reply_q.put(("error", cmd_exc))

                try:
                    page.evaluate(RESTORE_STICKY_HEADERS_JS)
                except Exception:
                    pass

        except SSRFProtectionError as exc:
            self._ready_q.put(("error", exc))
        except (PlaywrightTimeoutError, PlaywrightError) as exc:
            self._ready_q.put(("error", RuntimeError(_friendly_playwright_error(exc))))
        except Exception as exc:
            logger.exception("Manual capture session worker error", exc_info=exc)
            self._ready_q.put(("error", exc))
        finally:
            self._closed.set()
            if browser is not None:
                try:
                    browser.close()
                except Exception:
                    pass


class ManualCaptureSessionManager:
    """Process-local registry for interactive Chromium manual scroll sessions."""

    MAX_SESSIONS_PER_USER = 3
    SESSION_IDLE_TTL_SEC = 600.0

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._sessions: dict[str, ManualCaptureSession] = {}

    def _cleanup_stale_locked(self) -> None:
        now = time.monotonic()
        stale_ids = [
            sid
            for sid, sess in self._sessions.items()
            if sess._closed.is_set() or (now - sess.last_active_at) > self.SESSION_IDLE_TTL_SEC
        ]
        for sid in stale_ids:
            sess = self._sessions.pop(sid, None)
            if sess is not None:
                sess.close()

    def create_session(self, **kwargs) -> tuple[ManualCaptureSession, dict]:
        user_id = int(kwargs["user_id"])
        session_id = str(uuid.uuid4())
        with self._lock:
            self._cleanup_stale_locked()
            user_sessions = [s for s in self._sessions.values() if s.user_id == user_id]
            while len(user_sessions) >= self.MAX_SESSIONS_PER_USER:
                oldest = min(user_sessions, key=lambda s: s.created_at)
                self._sessions.pop(oldest.session_id, None)
                user_sessions.remove(oldest)
                oldest.close()

            sess = ManualCaptureSession(session_id=session_id, **kwargs)
            self._sessions[session_id] = sess

        try:
            init_state = sess.wait_until_ready()
            return sess, init_state
        except Exception:
            with self._lock:
                self._sessions.pop(session_id, None)
            sess.close()
            raise

    def get_session(self, session_id: str, user_id: int) -> ManualCaptureSession | None:
        with self._lock:
            self._cleanup_stale_locked()
            sess = self._sessions.get(str(session_id))
            if sess is None or sess.user_id != int(user_id):
                return None
            return sess

    def remove_session(self, session_id: str) -> None:
        with self._lock:
            sess = self._sessions.pop(str(session_id), None)
        if sess is not None:
            sess.close()

    def close_all_for_user(self, user_id: int) -> None:
        with self._lock:
            user_sids = [sid for sid, s in self._sessions.items() if s.user_id == int(user_id)]
            to_close = [self._sessions.pop(sid) for sid in user_sids]
        for sess in to_close:
            sess.close()


manual_session_manager = ManualCaptureSessionManager()
