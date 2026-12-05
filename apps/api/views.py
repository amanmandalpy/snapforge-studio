"""REST API views for captures, screenshots, media access, exports, edits, and Chrome Extension."""

from __future__ import annotations

import base64
import binascii

from django.conf import settings
from django.db.models import Q
from django.http import FileResponse, Http404, HttpResponse
from django.shortcuts import get_object_or_404
from rest_framework import generics, permissions, status
from rest_framework.authtoken.models import Token
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.models import UserPreferences
from apps.capture_engine.executor import submit_capture_job
from apps.capture_engine.interactive_session import manual_session_manager
from apps.capture_engine.paginator import paginate_image_bytes_to_folder, update_manifest_screenshot_id
from apps.capture_engine.playwright_engine import capture_webpage_viewport_for_area
from apps.capture_engine.stitcher import CapturedTile, stitch_manual_tiles
from apps.capture_engine.visual_stitcher import stitch_visual_scroll_frames
from apps.core.security import ImageValidationError, SSRFProtectionError, sanitize_filename, validate_uploaded_image
from apps.image_editor.services import apply_pillow_transforms, save_edited_screenshot_bytes
from apps.screenshots.enhancer import render_enhanced_copy_bytes, save_enhanced_screenshot_copy
from apps.screenshots.models import CaptureJob, Screenshot
from apps.screenshots.services import (
    build_combined_copy_image,
    compute_composite_plan,
    export_screenshot_bytes,
    export_screenshot_page_bytes,
    export_screenshot_sheet_bytes,
    get_screenshot_pages_info,
    save_screenshot_from_bytes,
)

from .permissions import IsOwner
from .serializers import (
    CaptureJobSerializer,
    ScreenshotSerializer,
    StartCaptureSerializer,
    UserPreferencesSerializer,
)
from .throttles import CaptureRateThrottle, UploadRateThrottle


def _decode_image_from_request(request) -> bytes:
    """Extract raw image bytes from multipart file 'image' or JSON base64 'image_data'."""
    uploaded = request.FILES.get("image")
    if uploaded is not None:
        return uploaded.read()

    data_uri = request.data.get("image_data") or request.data.get("image_base64")
    if isinstance(data_uri, str) and data_uri.strip():
        payload = data_uri.strip()
        if "," in payload and payload.startswith("data:"):
            payload = payload.split(",", 1)[1]
        try:
            return base64.b64decode(payload, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise ImageValidationError("Invalid base64 image payload.") from exc

    raise ImageValidationError("No image file or image_data was provided.")


class PreferencesView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        prefs, _ = UserPreferences.objects.get_or_create(user=request.user)
        token, _ = Token.objects.get_or_create(user=request.user)
        data = UserPreferencesSerializer(prefs).data
        data["extension_token"] = token.key
        return Response(data)

    def patch(self, request):
        prefs, _ = UserPreferences.objects.get_or_create(user=request.user)
        serializer = UserPreferencesSerializer(prefs, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializer.data)


class RotateExtensionTokenView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request):
        Token.objects.filter(user=request.user).delete()
        token = Token.objects.create(user=request.user)
        return Response({"extension_token": token.key}, status=status.HTTP_200_OK)


class StartCaptureView(APIView):
    permission_classes = [permissions.IsAuthenticated]
    throttle_classes = [CaptureRateThrottle]

    def post(self, request):
        serializer = StartCaptureSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        job = CaptureJob.objects.create(
            user=request.user,
            target_url=data["target_url"],
            capture_mode=data["capture_mode"],
            viewport_preset=data["viewport_preset"],
            viewport_width=data["viewport_width"],
            viewport_height=data["viewport_height"],
            device_scale_factor=data["device_scale_factor"],
            image_format=data["image_format"],
            quality=data["quality"],
            hide_sticky_headers=data["hide_sticky_headers"],
            wait_for_lazy_images=data["wait_for_lazy_images"],
            scroll_step_px=data["scroll_step_px"],
            scroll_delay_ms=data["scroll_delay_ms"],
            max_scroll_px=data["max_scroll_px"],
            max_duration_sec=data["max_duration_sec"],
            max_pages=data["max_pages"],
            status="queued",
            progress_percent=2,
            status_message="Queued for Chromium capture...",
        )
        backend_used = submit_capture_job(str(job.id))
        resp = CaptureJobSerializer(job).data
        resp["dispatcher"] = backend_used
        return Response(resp, status=status.HTTP_202_ACCEPTED)


class AreaPreviewCaptureView(APIView):
    """
    Capture a fast webpage render for Mode 3 interactive area selection
    without adding uncropped intermediate images to history.
    """

    permission_classes = [permissions.IsAuthenticated]
    throttle_classes = [CaptureRateThrottle]

    def post(self, request):
        raw_url = str(request.data.get("target_url", "")).strip()
        try:
            vw = max(320, min(3840, int(request.data.get("viewport_width", 1440))))
            vh = max(320, min(2160, int(request.data.get("viewport_height", 900))))
        except (TypeError, ValueError):
            vw, vh = 1440, 900
        full_page = str(request.data.get("full_page", "false")).lower() in {"1", "true", "yes"}

        try:
            png_bytes, final_url, w, h = capture_webpage_viewport_for_area(
                raw_url,
                viewport_width=vw,
                viewport_height=vh,
                full_page=full_page,
            )
        except SSRFProtectionError as exc:
            return Response({"error": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as exc:
            msg = str(exc) if settings.DEBUG else "Could not capture webpage preview. Verify the URL is reachable."
            return Response({"error": msg}, status=status.HTTP_502_BAD_GATEWAY)

        data_uri = "data:image/png;base64," + base64.b64encode(png_bytes).decode("ascii")
        return Response(
            {
                "image_data": data_uri,
                "source_url": final_url,
                "width": w,
                "height": h,
            },
            status=status.HTTP_200_OK,
        )


class StitchVisualFramesView(APIView):
    """
    Stitch sequentially captured getDisplayMedia screen/window frames into one
    tall continuous screenshot, handling stationary headers/sidebars cleanly.
    """

    permission_classes = [permissions.IsAuthenticated]
    throttle_classes = [UploadRateThrottle]
    parser_classes = [MultiPartParser, FormParser]

    def post(self, request):
        files = request.FILES.getlist("frames")
        if not files:
            return Response({"error": "No captured frames were uploaded."}, status=status.HTTP_400_BAD_REQUEST)
        max_frames = int(getattr(settings, "CAPTURE_MAX_PAGES", 250))
        if len(files) > max_frames:
            return Response(
                {"error": f"Maximum {max_frames} scroll frames can be stitched per capture."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        raw_frames: list[bytes] = []
        total_bytes = 0
        max_total_bytes = max(150, getattr(settings, "MAX_UPLOAD_MB", 50)) * 1024 * 1024

        for fh in files:
            chunk = fh.read()
            total_bytes += len(chunk)
            if total_bytes > max_total_bytes:
                return Response(
                    {"error": f"Total uploaded frames exceed {getattr(settings, 'MAX_UPLOAD_MB', 50)} MB limit."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            try:
                validate_uploaded_image(chunk, max_mb=20, max_width=8000, max_height=8000)
            except ImageValidationError as exc:
                return Response({"error": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
            raw_frames.append(chunk)

        mode = str(request.data.get("mode", "save")).lower()
        fmt = str(request.data.get("image_format", "PNG")).upper()
        if fmt not in {"PNG", "JPG", "JPEG"}:
            fmt = "PNG"
        fmt = "JPG" if fmt == "JPEG" else fmt

        try:
            quality = max(10, min(100, int(request.data.get("quality", 92))))
        except (TypeError, ValueError):
            quality = 92

        max_h = getattr(settings, "CAPTURE_MAX_IMAGE_HEIGHT", 160000)
        scroll_positions_raw = request.data.get("scroll_positions")
        if scroll_positions_raw:
            import json as _json

            try:
                pos_list = _json.loads(scroll_positions_raw)
                dpr_val = float(request.data.get("dpr", 1.0) or 1.0)
                if isinstance(pos_list, list) and len(pos_list) == len(raw_frames):
                    tiles_for_manual = [
                        CapturedTile(
                            image_bytes=fb,
                            scroll_y=int(pos_list[idx]),
                            viewport_height=0,
                            total_height=0,
                            dpr=dpr_val,
                        )
                        for idx, fb in enumerate(raw_frames)
                    ]
                    out_bytes, width, height, is_partial, partial_reason = stitch_manual_tiles(
                        tiles_for_manual,
                        max_height=max_h,
                        output_format="PNG" if mode == "preview_for_area" else fmt,
                        quality=quality,
                    )
                else:
                    raise ValueError("Mismatched scroll_positions length.")
            except Exception:
                out_bytes, width, height, is_partial, partial_reason = stitch_visual_scroll_frames(
                    raw_frames,
                    max_height=max_h,
                    output_format="PNG" if mode == "preview_for_area" else fmt,
                    quality=quality,
                )
        else:
            out_bytes, width, height, is_partial, partial_reason = stitch_visual_scroll_frames(
                raw_frames,
                max_height=max_h,
                output_format="PNG" if mode == "preview_for_area" else fmt,
                quality=quality,
            )

        if mode == "preview_for_area":
            data_uri = "data:image/png;base64," + base64.b64encode(out_bytes).decode("ascii")
            return Response(
                {
                    "image_data": data_uri,
                    "width": width,
                    "height": height,
                    "is_partial": is_partial,
                    "partial_reason": partial_reason,
                    "frames_stitched": len(raw_frames),
                },
                status=status.HTTP_200_OK,
            )

        allowed_types = {c[0] for c in Screenshot.CAPTURE_TYPE_CHOICES}
        capture_type = request.data.get("capture_type", "computer_screen")
        if capture_type not in allowed_types:
            capture_type = "computer_screen"

        filename = str(request.data.get("filename", "scrolling-window")).strip()
        folder_name, manifest = paginate_image_bytes_to_folder(
            out_bytes,
            capture_type=capture_type,
            capture_mode="scrolling_window",
            viewport_width=width,
            target_page_height=820,
            is_partial=is_partial,
            partial_reason=partial_reason,
        )
        screenshot = save_screenshot_from_bytes(
            user=request.user,
            raw_bytes=out_bytes,
            filename=filename,
            image_format=fmt,
            quality=quality,
            capture_type=capture_type,
            viewport_preset="custom",
            viewport_width=width,
            viewport_height=height,
            is_partial=is_partial,
            partial_reason=partial_reason,
            metadata={
                "frames_stitched": len(raw_frames),
                "origin": "scrolling_window",
                "capture_folder": folder_name,
                "total_pages": manifest["total_pages"],
            },
        )
        screenshot.capture_folder = folder_name
        screenshot.save(update_fields=["capture_folder", "updated_at"])
        update_manifest_screenshot_id(folder_name, str(screenshot.id))
        return Response(ScreenshotSerializer(screenshot).data, status=status.HTTP_201_CREATED)


class CaptureJobStatusView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request, job_id):
        job = get_object_or_404(CaptureJob, pk=job_id, user=request.user)
        return Response(CaptureJobSerializer(job).data)


class CaptureJobControlView(APIView):
    permission_classes = [permissions.IsAuthenticated]
    action_type: str = ""

    def post(self, request, job_id):
        job = get_object_or_404(CaptureJob, pk=job_id, user=request.user)

        if self.action_type == "pause":
            if job.is_terminal:
                return Response(
                    {"error": f"Cannot pause a job in '{job.status}' state."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            job.control_signal = "pause"
            job.status_message = "Pause requested..."
            job.save(update_fields=["control_signal", "status_message", "updated_at"])
            return Response(CaptureJobSerializer(job).data)

        if self.action_type == "resume":
            if job.is_terminal:
                return Response(
                    {"error": f"Cannot resume a job in '{job.status}' state."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            job.control_signal = "run"
            job.status = "scrolling"
            job.status_message = "Resuming capture..."
            job.save(update_fields=["control_signal", "status", "status_message", "updated_at"])
            return Response(CaptureJobSerializer(job).data)

        if self.action_type == "cancel":
            if job.is_terminal:
                return Response(CaptureJobSerializer(job).data)
            job.control_signal = "cancel"
            job.status_message = "Cancellation requested..."
            job.save(update_fields=["control_signal", "status_message", "updated_at"])
            return Response(CaptureJobSerializer(job).data)

        if self.action_type == "restart":
            new_job = CaptureJob.objects.create(
                user=request.user,
                target_url=job.target_url,
                capture_mode=job.capture_mode,
                viewport_preset=job.viewport_preset,
                viewport_width=job.viewport_width,
                viewport_height=job.viewport_height,
                device_scale_factor=getattr(job, "device_scale_factor", 1) or 1,
                image_format=job.image_format,
                quality=job.quality,
                hide_sticky_headers=job.hide_sticky_headers,
                wait_for_lazy_images=job.wait_for_lazy_images,
                scroll_step_px=job.scroll_step_px,
                scroll_delay_ms=job.scroll_delay_ms,
                max_scroll_px=job.max_scroll_px,
                max_duration_sec=job.max_duration_sec,
                max_pages=getattr(job, "max_pages", 250) or 250,
                status="queued",
                progress_percent=2,
                status_message="Restarting capture job...",
            )
            submit_capture_job(str(new_job.id))
            return Response(CaptureJobSerializer(new_job).data, status=status.HTTP_202_ACCEPTED)

        return Response({"error": "Invalid control action."}, status=status.HTTP_400_BAD_REQUEST)


class ScreenshotUploadView(APIView):
    """Upload screen captures, selected-area crops, or Chrome Extension images."""

    permission_classes = [permissions.IsAuthenticated]
    throttle_classes = [UploadRateThrottle]
    parser_classes = [MultiPartParser, FormParser, JSONParser]
    default_capture_type = "computer_screen"

    def post(self, request):
        try:
            raw_bytes = _decode_image_from_request(request)
            validate_uploaded_image(
                raw_bytes,
                max_mb=getattr(settings, "MAX_UPLOAD_MB", 50),
                max_width=getattr(settings, "CAPTURE_MAX_IMAGE_WIDTH", 8000) * 2,
                max_height=getattr(settings, "CAPTURE_MAX_IMAGE_HEIGHT", 160000),
            )
        except ImageValidationError as exc:
            return Response({"error": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        allowed_types = {c[0] for c in Screenshot.CAPTURE_TYPE_CHOICES}
        capture_type = request.data.get("capture_type", self.default_capture_type)
        if capture_type not in allowed_types:
            capture_type = self.default_capture_type

        fmt = str(request.data.get("image_format", "PNG")).upper()
        if fmt not in {"PNG", "JPG", "JPEG"}:
            fmt = "PNG"
        fmt = "JPG" if fmt == "JPEG" else fmt

        try:
            quality = max(10, min(100, int(request.data.get("quality", 92))))
            vw = max(1, int(request.data.get("viewport_width", 1440)))
            vh = max(1, int(request.data.get("viewport_height", 900)))
        except (TypeError, ValueError):
            quality, vw, vh = 92, 1440, 900

        source_url = str(request.data.get("source_url", ""))[:2048]
        is_partial = str(request.data.get("is_partial", "false")).lower() in {"1", "true", "yes"}
        partial_reason = str(request.data.get("partial_reason", ""))[:500]
        filename = str(request.data.get("filename", ""))[:120]

        screenshot = save_screenshot_from_bytes(
            user=request.user,
            raw_bytes=raw_bytes,
            filename=filename,
            image_format=fmt,
            quality=quality,
            source_url=source_url,
            capture_type=capture_type,
            viewport_preset=str(request.data.get("viewport_preset", "custom"))[:32],
            viewport_width=vw,
            viewport_height=vh,
            is_partial=is_partial,
            partial_reason=partial_reason,
            metadata={"origin": "extension" if self.default_capture_type == "extension" else "web_ui"},
        )
        data = ScreenshotSerializer(screenshot).data
        data["open_url"] = f"/?screenshot={screenshot.id}"
        return Response(data, status=status.HTTP_201_CREATED)


class ExtensionPingView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        return Response(
            {
                "ok": True,
                "username": request.user.username,
                "service": "SnapForge Studio API",
            }
        )


class ScreenshotListView(generics.ListAPIView):
    permission_classes = [permissions.IsAuthenticated]
    serializer_class = ScreenshotSerializer

    def get_queryset(self):
        qs = Screenshot.objects.filter(user=self.request.user)
        q = self.request.query_params.get("q", "").strip()
        if q:
            qs = qs.filter(Q(filename__icontains=q) | Q(source_url__icontains=q))

        capture_type = self.request.query_params.get("capture_type", "").strip()
        if capture_type and capture_type != "all":
            qs = qs.filter(capture_type=capture_type)

        ordering = self.request.query_params.get("ordering", "newest").strip().lower()
        if ordering == "oldest":
            qs = qs.order_by("created_at")
        else:
            qs = qs.order_by("-created_at")
        return qs


class ScreenshotDetailView(generics.RetrieveUpdateDestroyAPIView):
    permission_classes = [permissions.IsAuthenticated, IsOwner]
    serializer_class = ScreenshotSerializer
    lookup_url_kwarg = "screenshot_id"

    def get_queryset(self):
        return Screenshot.objects.filter(user=self.request.user)

    def perform_update(self, serializer):
        instance = serializer.instance
        new_base = serializer.validated_data.get("filename")
        if new_base:
            ext = instance.extension
            clean_name = f"{sanitize_filename(new_base)}.{ext}"
            serializer.save(filename=clean_name)
        else:
            serializer.save()


class ScreenshotPagesView(APIView):
    """List zero-zoom readable slice URLs and bounds for a screenshot."""

    permission_classes = [permissions.IsAuthenticated]

    def get(self, request, screenshot_id):
        screenshot = get_object_or_404(Screenshot, pk=screenshot_id, user=request.user)
        return Response(get_screenshot_pages_info(screenshot))


class ScreenshotMediaView(APIView):
    """Serve stored screenshot image, readable slice/grid, or thumbnail securely to the owning user."""

    permission_classes = [permissions.IsAuthenticated]
    kind = "image"

    @staticmethod
    def _opt_int(val, *, lo: int, hi: int) -> int | None:
        if val is None or str(val).strip() == "":
            return None
        try:
            n = int(val)
            return n if lo <= n <= hi else None
        except ValueError:
            return None

    def get(self, request, screenshot_id):
        screenshot = get_object_or_404(Screenshot, pk=screenshot_id, user=request.user)
        cols_param = self._opt_int(request.query_params.get("cols"), lo=2, hi=5)
        fit_raw = request.query_params.get("fit_width")
        fit_width_param = self._opt_int(fit_raw, lo=320, hi=8000)

        sheet_param = request.query_params.get("sheet")
        if self.kind == "image" and sheet_param is not None:
            try:
                sheet_number = int(sheet_param)
            except ValueError:
                return Response({"error": "Invalid sheet number."}, status=status.HTTP_400_BAD_REQUEST)
            sheet_cap = None if fit_raw == "0" else (fit_width_param or 1920)
            try:
                data_bytes, content_type, _ = export_screenshot_sheet_bytes(
                    screenshot, sheet_number, fit_width=sheet_cap
                )
            except ValueError as exc:
                return Response({"error": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
            resp = HttpResponse(data_bytes, content_type=content_type)
            resp["X-Content-Type-Options"] = "nosniff"
            resp["Cache-Control"] = "private, max-age=300"
            return resp

        page_param = request.query_params.get("page")
        if self.kind == "image" and page_param is not None:
            try:
                page_number = int(page_param)
            except ValueError:
                return Response({"error": "Invalid page number."}, status=status.HTTP_400_BAD_REQUEST)
            raw_flag = request.query_params.get("raw", "").strip().lower() in {"1", "true", "yes"}
            try:
                data_bytes, content_type, _ = export_screenshot_page_bytes(
                    screenshot,
                    page_number,
                    with_header=not raw_flag,
                    fit_width=fit_width_param,
                )
            except ValueError as exc:
                return Response({"error": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
            resp = HttpResponse(data_bytes, content_type=content_type)
            resp["X-Content-Type-Options"] = "nosniff"
            resp["Cache-Control"] = "private, max-age=300"
            return resp

        layout = request.query_params.get("layout", "").strip().lower()
        if self.kind == "image" and layout == "combined":
            data_bytes, content_type = build_combined_copy_image(
                screenshot, cols=cols_param, fit_width=fit_width_param
            )
            resp = HttpResponse(data_bytes, content_type=content_type)
            resp["X-Content-Type-Options"] = "nosniff"
            resp["Cache-Control"] = "private, max-age=300"
            return resp
        if self.kind == "image" and layout == "grid":
            data_bytes, content_type, _ = export_screenshot_bytes(
                screenshot, fmt="PNG_GRID", cols=cols_param, fit_width=fit_width_param
            )
            resp = HttpResponse(data_bytes, content_type=content_type)
            resp["X-Content-Type-Options"] = "nosniff"
            resp["Cache-Control"] = "private, max-age=300"
            return resp

        field = screenshot.thumbnail if self.kind == "thumbnail" else screenshot.image
        if not field:
            field = screenshot.image
        if not field:
            raise Http404("Screenshot media not found.")

        content_type = "image/jpeg" if (self.kind == "thumbnail" or screenshot.image_format == "JPG") else "image/png"
        response = FileResponse(field.open("rb"), content_type=content_type)
        response["X-Content-Type-Options"] = "nosniff"
        response["Cache-Control"] = "private, max-age=300"
        return response


class ScreenshotDownloadView(APIView):
    """Download screenshot in PNG, JPG, or full-height PNG-to-PDF format."""

    permission_classes = [permissions.IsAuthenticated]

    def get(self, request, screenshot_id):
        screenshot = get_object_or_404(Screenshot, pk=screenshot_id, user=request.user)
        fmt = (
            request.query_params.get("export_format")
            or request.query_params.get("format")
            or screenshot.image_format
            or "PNG"
        ).upper()
        pdf_mode = request.query_params.get("pdf_mode", "continuous").lower()
        custom_name = request.query_params.get("filename", "").strip()
        cols_param = ScreenshotMediaView._opt_int(request.query_params.get("cols"), lo=2, hi=5)
        fit_width_param = ScreenshotMediaView._opt_int(request.query_params.get("fit_width"), lo=320, hi=8000)
        include_labels = request.query_params.get("include_labels", "").strip().lower() in {"1", "true", "yes"}
        sharpness = ScreenshotMediaView._opt_int(request.query_params.get("sharpness"), lo=0, hi=100) or 0
        contrast = ScreenshotMediaView._opt_int(request.query_params.get("contrast"), lo=-40, hi=50) or 0
        brightness = ScreenshotMediaView._opt_int(request.query_params.get("brightness"), lo=-40, hi=40) or 0
        denoise = ScreenshotMediaView._opt_int(request.query_params.get("denoise"), lo=0, hi=100) or 0
        try:
            quality = max(10, min(100, int(request.query_params.get("quality", 92))))
        except ValueError:
            quality = 92

        try:
            if (sharpness or contrast or brightness or denoise) and fmt in {"PNG", "JPG", "JPEG"}:
                data_bytes, content_type, ext = render_enhanced_copy_bytes(
                    screenshot,
                    sharpness=sharpness,
                    contrast=contrast,
                    brightness=brightness,
                    denoise=denoise,
                    fmt=fmt,
                    quality=quality,
                )
            else:
                data_bytes, content_type, ext = export_screenshot_bytes(
                    screenshot,
                    fmt=fmt,
                    quality=quality,
                    pdf_mode=pdf_mode,
                    cols=cols_param,
                    fit_width=fit_width_param,
                    include_labels=include_labels,
                )
        except ValueError as exc:
            return Response({"error": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        base_name = sanitize_filename(custom_name or screenshot.filename, default="screenshot")
        download_name = f"{base_name}.{ext}"

        resp = HttpResponse(data_bytes, content_type=content_type)
        resp["Content-Disposition"] = f'attachment; filename="{download_name}"'
        resp["Content-Length"] = str(len(data_bytes))
        resp["X-Content-Type-Options"] = "nosniff"
        return resp


class ScreenshotEditView(APIView):
    """Save client Canvas-edited image (preserving original unless save_mode='overwrite')."""

    permission_classes = [permissions.IsAuthenticated]
    parser_classes = [MultiPartParser, FormParser, JSONParser]

    def post(self, request, screenshot_id):
        original = get_object_or_404(Screenshot, pk=screenshot_id, user=request.user)
        save_mode = str(request.data.get("save_mode", "copy")).lower()
        if save_mode not in {"copy", "overwrite"}:
            save_mode = "copy"

        filename = str(request.data.get("filename", "")).strip()
        fmt = request.data.get("image_format")
        try:
            quality = max(10, min(100, int(request.data.get("quality", 92))))
        except (TypeError, ValueError):
            quality = 92

        try:
            raw_bytes = _decode_image_from_request(request)
            saved = save_edited_screenshot_bytes(
                original=original,
                user=request.user,
                raw_bytes=raw_bytes,
                save_mode=save_mode,
                filename=filename,
                image_format=fmt,
                quality=quality,
            )
        except ImageValidationError as exc:
            return Response({"error": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        return Response(
            ScreenshotSerializer(saved).data,
            status=status.HTTP_200_OK if save_mode == "overwrite" else status.HTTP_201_CREATED,
        )


class ScreenshotEnhanceView(APIView):
    """
    Save an optionally clarity-enhanced output copy (never mutates original screenshot)
    or return Mode C composite dimension guidance via GET.
    """

    permission_classes = [permissions.IsAuthenticated]

    def get(self, request, screenshot_id):
        screenshot = get_object_or_404(Screenshot, pk=screenshot_id, user=request.user)
        cols = ScreenshotMediaView._opt_int(request.query_params.get("cols"), lo=2, hi=5)
        fit_width = ScreenshotMediaView._opt_int(request.query_params.get("fit_width"), lo=320, hi=8000)
        return Response(
            compute_composite_plan(
                screenshot.width or 1200,
                screenshot.height or 900,
                cols=cols,
                fit_width=fit_width,
            )
        )

    def post(self, request, screenshot_id):
        screenshot = get_object_or_404(Screenshot, pk=screenshot_id, user=request.user)
        sharpness = ScreenshotMediaView._opt_int(request.data.get("sharpness"), lo=0, hi=100) or 0
        contrast = ScreenshotMediaView._opt_int(request.data.get("contrast"), lo=-40, hi=50) or 0
        brightness = ScreenshotMediaView._opt_int(request.data.get("brightness"), lo=-40, hi=40) or 0
        denoise = ScreenshotMediaView._opt_int(request.data.get("denoise"), lo=0, hi=100) or 0
        filename = str(request.data.get("filename", "")).strip()

        saved = save_enhanced_screenshot_copy(
            screenshot,
            user=request.user,
            sharpness=sharpness,
            contrast=contrast,
            brightness=brightness,
            denoise=denoise,
            filename=filename,
        )
        return Response(ScreenshotSerializer(saved).data, status=status.HTTP_201_CREATED)


class ScreenshotTransformView(APIView):
    """Apply server-side Pillow transforms (crop, resize, rotate, flip, blur_regions)."""

    permission_classes = [permissions.IsAuthenticated]

    def post(self, request, screenshot_id):
        original = get_object_or_404(Screenshot, pk=screenshot_id, user=request.user)
        save_mode = str(request.data.get("save_mode", "copy")).lower()
        if save_mode not in {"copy", "overwrite"}:
            save_mode = "copy"

        filename = str(request.data.get("filename", "")).strip()
        fmt = request.data.get("image_format")
        try:
            quality = max(10, min(100, int(request.data.get("quality", 92))))
        except (TypeError, ValueError):
            quality = 92

        operations = {
            "crop": request.data.get("crop"),
            "resize": request.data.get("resize"),
            "rotate": request.data.get("rotate"),
            "flip": request.data.get("flip"),
            "blur_regions": request.data.get("blur_regions"),
        }

        try:
            saved = apply_pillow_transforms(
                original=original,
                user=request.user,
                operations=operations,
                save_mode=save_mode,
                filename=filename,
                image_format=fmt,
                quality=quality,
            )
        except ImageValidationError as exc:
            return Response({"error": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        return Response(
            ScreenshotSerializer(saved).data,
            status=status.HTTP_200_OK if save_mode == "overwrite" else status.HTTP_201_CREATED,
        )


class ScreenshotEnhanceView(APIView):
    """
    Save an optionally clarity-enhanced output copy (never mutates original screenshot)
    or return Mode C composite dimension guidance via GET.
    """

    permission_classes = [permissions.IsAuthenticated]

    def get(self, request, screenshot_id):
        screenshot = get_object_or_404(Screenshot, pk=screenshot_id, user=request.user)
        cols = ScreenshotMediaView._opt_int(request.query_params.get("cols"), lo=2, hi=5)
        fit_width = ScreenshotMediaView._opt_int(request.query_params.get("fit_width"), lo=320, hi=8000)
        return Response(
            compute_composite_plan(
                screenshot.width or 1200,
                screenshot.height or 900,
                cols=cols,
                fit_width=fit_width,
            )
        )

    def post(self, request, screenshot_id):
        screenshot = get_object_or_404(Screenshot, pk=screenshot_id, user=request.user)
        sharpness = ScreenshotMediaView._opt_int(request.data.get("sharpness"), lo=0, hi=100) or 0
        contrast = ScreenshotMediaView._opt_int(request.data.get("contrast"), lo=-40, hi=50) or 0
        brightness = ScreenshotMediaView._opt_int(request.data.get("brightness"), lo=-40, hi=40) or 0
        denoise = ScreenshotMediaView._opt_int(request.data.get("denoise"), lo=0, hi=100) or 0
        filename = str(request.data.get("filename", "")).strip()

        saved = save_enhanced_screenshot_copy(
            screenshot,
            user=request.user,
            sharpness=sharpness,
            contrast=contrast,
            brightness=brightness,
            denoise=denoise,
            filename=filename,
        )
        return Response(ScreenshotSerializer(saved).data, status=status.HTTP_201_CREATED)


class ManualCaptureStartView(APIView):
    """Mode B: Start interactive Chromium manual scroll & drag capture session."""

    permission_classes = [permissions.IsAuthenticated]
    throttle_classes = [CaptureRateThrottle]

    def post(self, request):
        raw_url = str(request.data.get("target_url", "")).strip()
        preset = str(request.data.get("viewport_preset", "desktop")).strip()
        preset_map = {
            "desktop": (1440, 900),
            "desktop_fhd": (1920, 1080),
            "tablet": (768, 1024),
            "mobile": (390, 844),
        }
        dw, dh = preset_map.get(preset, (1440, 900))
        try:
            vw = max(320, min(3840, int(request.data.get("viewport_width") or dw)))
            vh = max(320, min(2160, int(request.data.get("viewport_height") or dh)))
            dpr = max(1, min(2, int(request.data.get("device_scale_factor") or 1)))
        except (TypeError, ValueError):
            vw, vh, dpr = dw, dh, 1

        hide_sticky = str(request.data.get("hide_sticky_headers", "true")).lower() in {"1", "true", "yes"}
        wait_lazy = str(request.data.get("wait_for_lazy_images", "true")).lower() in {"1", "true", "yes"}

        try:
            _, state = manual_session_manager.create_session(
                user_id=request.user.id,
                target_url=raw_url,
                viewport_width=vw,
                viewport_height=vh,
                viewport_preset=preset,
                device_scale_factor=dpr,
                hide_sticky_headers=hide_sticky,
                wait_for_lazy_images=wait_lazy,
            )
            return Response(state, status=status.HTTP_201_CREATED)
        except SSRFProtectionError as exc:
            return Response({"error": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as exc:
            msg = str(exc) if settings.DEBUG else "Could not open webpage for interactive scroll capture."
            return Response({"error": msg}, status=status.HTTP_502_BAD_GATEWAY)


class ManualCaptureScrollView(APIView):
    """Mode B: Scroll interactive Chromium session (wheel / drag scrollbar / keyboard) & optionally capture view."""

    permission_classes = [permissions.IsAuthenticated]

    def post(self, request, session_id):
        sess = manual_session_manager.get_session(str(session_id), request.user.id)
        if sess is None:
            return Response({"error": "Manual capture session not found or expired."}, status=status.HTTP_404_NOT_FOUND)
        try:
            target_y = max(0, int(request.data.get("scroll_y", 0)))
        except (TypeError, ValueError):
            target_y = 0
        auto_cap = str(request.data.get("auto_capture", "true")).lower() in {"1", "true", "yes"}
        try:
            state = sess.scroll_to(target_y, auto_capture=auto_cap)
            return Response(state, status=status.HTTP_200_OK)
        except Exception as exc:
            msg = str(exc) if settings.DEBUG else "Could not scroll interactive session."
            return Response({"error": msg}, status=status.HTTP_400_BAD_REQUEST)


class ManualCaptureViewSnapshotView(APIView):
    """Mode B: Explicitly capture the currently visible viewport slice."""

    permission_classes = [permissions.IsAuthenticated]

    def post(self, request, session_id):
        sess = manual_session_manager.get_session(str(session_id), request.user.id)
        if sess is None:
            return Response({"error": "Manual capture session not found or expired."}, status=status.HTTP_404_NOT_FOUND)
        try:
            state = sess.capture_current_view()
            return Response(state, status=status.HTTP_200_OK)
        except Exception as exc:
            msg = str(exc) if settings.DEBUG else "Could not capture current view."
            return Response({"error": msg}, status=status.HTTP_400_BAD_REQUEST)


class ManualCaptureControlView(APIView):
    """Mode B: Pause, Resume, Reset, or Cancel an interactive scroll capture session."""

    permission_classes = [permissions.IsAuthenticated]

    def post(self, request, session_id):
        sess = manual_session_manager.get_session(str(session_id), request.user.id)
        if sess is None:
            return Response({"error": "Manual capture session not found or expired."}, status=status.HTTP_404_NOT_FOUND)
        action = str(request.data.get("action", "")).lower().strip()
        try:
            state = sess.control(action)
            if action == "cancel":
                manual_session_manager.remove_session(str(session_id))
            return Response(state, status=status.HTTP_200_OK)
        except Exception as exc:
            msg = str(exc) if settings.DEBUG else "Invalid control command for session."
            return Response({"error": msg}, status=status.HTTP_400_BAD_REQUEST)


class ManualCaptureFinishView(APIView):
    """Mode B: Stitch all manually scrolled/dragged captures into one seamless image and save."""

    permission_classes = [permissions.IsAuthenticated]

    def post(self, request, session_id):
        sess = manual_session_manager.get_session(str(session_id), request.user.id)
        if sess is None:
            return Response({"error": "Manual capture session not found or expired."}, status=status.HTTP_404_NOT_FOUND)
        fmt = str(request.data.get("image_format", "PNG")).upper()
        if fmt not in {"PNG", "JPG", "JPEG"}:
            fmt = "PNG"
        fmt = "JPG" if fmt == "JPEG" else fmt
        try:
            quality = max(10, min(100, int(request.data.get("quality", 92))))
        except (TypeError, ValueError):
            quality = 92

        try:
            res = sess.finish(image_format=fmt, quality=quality)
        except Exception as exc:
            manual_session_manager.remove_session(str(session_id))
            msg = str(exc) if settings.DEBUG else "Failed to stitch captured views."
            return Response({"error": msg}, status=status.HTTP_400_BAD_REQUEST)

        manual_session_manager.remove_session(str(session_id))

        folder_name, manifest = paginate_image_bytes_to_folder(
            res["image_bytes"],
            source_url=res["source_url"],
            capture_type="scroll_stitch",
            capture_mode="manual_scroll",
            device_scale_factor=sess.device_scale_factor,
            viewport_width=sess.viewport_width,
            viewport_height=sess.viewport_height,
            target_page_height=820,
            scroll_container_mode=res["scroll_mode"],
            is_partial=res["is_partial"],
            partial_reason=res["partial_reason"],
        )

        screenshot = save_screenshot_from_bytes(
            user=request.user,
            raw_bytes=res["image_bytes"],
            image_format=fmt,
            quality=quality,
            source_url=res["source_url"],
            capture_type="scroll_stitch",
            viewport_preset=sess.viewport_preset,
            viewport_width=sess.viewport_width,
            viewport_height=sess.viewport_height,
            is_partial=res["is_partial"],
            partial_reason=res["partial_reason"],
            metadata={
                "page_title": res["page_title"],
                "tiles_captured": res["tiles_count"],
                "total_page_height": res["total_page_height"],
                "capture_folder": folder_name,
                "total_pages": manifest["total_pages"],
                "origin": "manual_scroll_drag",
            },
        )
        screenshot.capture_folder = folder_name
        screenshot.save(update_fields=["capture_folder", "updated_at"])
        update_manifest_screenshot_id(folder_name, str(screenshot.id))
        return Response(ScreenshotSerializer(screenshot).data, status=status.HTTP_201_CREATED)
