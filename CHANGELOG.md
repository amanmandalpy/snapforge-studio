# SnapForge Studio — Changelog

## v1.0.0 — Final Client Handover & HD Readability Release (`2026-12-05`)

### Highlights & New Capabilities
- **Native 1:1 HD Readability Pipeline:**
  - Switched live `getDisplayMedia` Scrolling Window frame capture in `static/js/capture.js` from lossy JPEG (`0.94`) to lossless PNG frames (`frame_N.png`) to preserve sharp text and small version numbers.
  - Preserved full original width & height across Mode A (`PNG`/`JPG`/`PDF`), Mode B (`ZIP_PAGES`), Mode C (`PNG_GRID`/`JPG_GRID`), and `#areaSelectorModal` clipboard copy (`exportClipboardWidescreenBlob` without mandatory 1920/2048 downscaling; `2048px` optimization made strictly optional via opt-in checkboxes/dropdown).
- **Smart Tiled Image Viewer (`static/js/smart_viewer.js`):**
  - Added tiled `<= 2048px` vertical `ImageBitmap` strip caching with viewport-sized DPR canvas rendering (`SmartImageViewer`) so multi-thousand-pixel screenshots zoom smoothly (`Fit`, `100%`, `150%`, `200%`, `300%`, `400%`, `Reset`) without hitting browser GPU texture limits.
  - Added cursor-centered mouse-wheel zoom (`Ctrl+Wheel` and toggleable **Wheel Zoom**), smooth click-and-drag panning, Fullscreen Preview modal zoom (`#fullReaderModal`), Zoom presets (`Fit / 100% / 200%`) inside `#areaSelectorModal`, and live `Source vs View` resolution chips.
  - Bounded `ScreenshotEditor` undo buffers for large canvases and added `ImageBitmap`/canvas resource disposal on clear/close.
- **Smart Long Screenshot Exports (Modes A, B, C):**
  - Fixed `find_clean_gutter_cut_y()` in `apps/capture_engine/paginator.py` to evaluate horizontal per-channel variance + outer margin color matching so dark-slate/tinted themes split accurately at horizontal gutters instead of slicing app cards or rows.
  - Added optional outside `Part 1/N` labels (`include_labels=True`), user-selectable `2..5` columns (`#exportColsSelect`), optional `<=2048px` fit toggle (`#chkExportFit2048`), and wide composite readability warnings (`compute_composite_plan`, `#compositeWarningBanner`).
- **Optional Non-Destructive Text Clarity Enhancement (`apps/screenshots/enhancer.py`):**
  - Added luminance (`Y`)-channel contrast, brightness, edge-preserving denoise, and halo-clamped unsharp mask filters for live preview inspection and separate enhanced copies (`POST /api/screenshots/<id>/enhance/` & `/download/` params) without mutating original source pixels.
- **Capture Studio UI/UX Redesign & Resilient Error Handling:**
  - Reorganized Capture Studio (`templates/dashboard/index.html`, `static/css/app.css`) into clear numbered sections (1 & 3 Webpage + Manual Scroll, 2 Desktop & Window, 4 Area Selection, 5 Screenshot Viewer, 6 Export & Download), added dismissible Quick Start Onboarding (`#onboardingCard`), live network disconnect banner (`#networkStatusBanner`), wrapped retry error handling (`#btnJobRetry`), and requested optional Chrome Extension origin permissions on custom production URLs (`chrome_extension/popup.js`).
- **Security & Production Infrastructure:**
  - Added `ensure_sufficient_storage()` / `StorageQuotaError` (`HTTP 507`), masked non-debug database errors on `/health/` and manual/Playwright exceptions, added `never_cache` headers on auth views, and custom error templates (`templates/403.html`, `404.html`, `500.html`).
  - Added Nginx (`deploy/nginx/snapforge.conf`), systemd (`deploy/systemd/snapforge.service` using `--workers 1 --worker-class gthread --threads 8` for process-affinity-safe Mode B sessions), backup/restore scripts (`deploy/scripts/backup.sh`, `restore.sh`), updated `Dockerfile`/`Procfile`/`.env.example`, and complete cloud handover docs (`SERVERUPLOAD.md`, `USER_GUIDE.md`, `SECURITY_REVIEW.md`, `RELEASE_CHECKLIST.md`, `TEST_REPORT.md`).
