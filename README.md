# SnapForge Studio — Professional Full-Page, Screen & Area Screenshot Platform

**SnapForge Studio** is a full-stack production screenshot application powered by **Django**, **Django REST Framework**, **PostgreSQL**, **Playwright + Chromium**, **Pillow**, **Browser Screen Capture API**, **HTML5 Canvas**, and a **Chrome Extension (Manifest V3)**.

---

## Core Capabilities

### 1. Mode 1 — Full Webpage Screenshot (`Playwright + Chromium`)
- Captures complete webpages from top to bottom regardless of height.
- Uses `page.screenshot(full_page=True)` as the primary capture method for standard pages, and seamlessly executes the **Intelligent Scroll & Stitch Engine** for ultra-long pages (`> 14,000px`), nested scrollable panes, or pause/resume captures.
- **Lazy Loading & Web Fonts**: Waits for `document.fonts.ready`, triggers `loading="lazy"` and `data-src` assets, and allows images in each viewport to finish decoding.
- **Sticky & Fixed Headers**: Automatically freezes `position: fixed` and `position: sticky` headers after `y=0` so navigation bars appear cleanly once at the top instead of repeating over content.
- **Device Viewport Presets**: Desktop (`1440×900`), Tablet (`768×1024`), Mobile (`390×844`), and Custom dimensions.

### 2. Mode 2 — Computer Screen Capture (`getDisplayMedia`)
- Uses `navigator.mediaDevices.getDisplayMedia()` with native browser permission prompts to capture:
  - Entire monitor / display
  - Specific application window
  - Browser tab
- Immediately stops all media capture tracks (`track.stop()`) once the frame is extracted.
- Clearly surfaces browser permission errors or unsupported environment diagnostics.

### 3. Mode 3 — Selected Area Screenshot
- Interactive rectangular selection overlay with drag-to-create, 8-handle resize, drag-to-move, touch (`PointerEvent`) support, live `W × H px` readout, Confirm, and Cancel.
- Supports selecting areas from live screen captures, existing preview screenshots, local image files, or directly inside any browser tab via the Chrome Extension.

### 4. Intelligent Automatic Scrolling & Stitching Engine
- Detects either document-level scrolling or dominant nested `overflow-y: auto/scroll` containers.
- Aligns overlapping viewport tiles via scroll-coordinate placement + NumPy seam refinement to prevent gaps, drift, and duplicates.
- **Infinite Scroll Guardrails**: Configurable `max_scroll_px`, `max_duration_sec`, `max_height`, and `scroll_delay_ms`. Partial captures are explicitly flagged (`is_partial=True`) with the exact truncation reason.
- **Interactive Controls**: Start, Pause, Resume, Cancel, Restart, and live progress/scroll metrics.

### 5. Chrome Extension (Manifest V3)
- Located in `chrome_extension/`.
- Captures visible viewport, interactive selected area, or auto-scrolled stitched full webpages using `chrome.tabs.captureVisibleTab` (with Chrome rate-limit throttling), `chrome.scripting`, `chrome.offscreen` canvas stitching, and Token-authenticated sync to the web app.

### 6. Preview, Clipboard, Export, Editor & History
- **Preview**: Bounded scrollable viewport for extremely tall images, Zoom In/Out, Fit to Screen, 100% Original size, dimensions, format, and file size badges.
- **Copy to Clipboard**: Real `ClipboardItem({ 'image/png': blob })` image copying (auto-converts JPG to PNG via Canvas), verified resolution before showing success, plus instant PNG download fallback on error.
- **Exports**: `PNG`, `JPG/JPEG` (with quality slider), `PDF (Continuous Full Single Page)`, and `PDF (Multi-Page Print)` — preserving 100% of tall webpage pixels without unexpected cropping.
- **Built-in Image Editor**: Crop, Resize (with aspect ratio lock), Rotate ±90°, Flip Horizontal, Text, Rectangles, Arrows, Freehand Draw, Gaussian/Pixelated Blur redaction, Undo, Redo, Reset to Original, Save as Copy (preserves original), Overwrite Original, and Download Edited.
- **History & Comparison**: PostgreSQL metadata + authenticated Django media storage, search by filename/URL, filter by mode, sort newest/oldest, rename, delete (with disk file cleanup), and Side-by-Side / Before-After Wipe Slider comparison.

---

## Project Structure

```text
whole_page_screenshot/
├── manage.py
├── requirements.txt
├── .env.example
├── pytest.ini
├── config/                    # Django settings, PostgreSQL config, Celery, URLs
├── apps/
│   ├── accounts/              # Auth views, UserPreferences, API tokens
│   ├── api/                   # DRF serializers, REST endpoints, throttles, permissions
│   ├── capture_engine/        # Playwright engine, scroll-stitcher, DOM helpers, executor
│   ├── core/                  # SSRF protections, file validation, dashboard, health check
│   ├── image_editor/          # Pillow editing & versioned persistence
│   └── screenshots/           # Screenshot & CaptureJob models, thumbnails, PDF/JPG/PNG export
├── templates/                 # Base, auth, and SaaS dashboard HTML5 templates
├── static/                    # Modular CSS and ES6 frontend modules
├── media/                     # Authenticated user screenshot & thumbnail storage
├── chrome_extension/          # Manifest V3 Chrome Extension
└── tests/                     # Unit, API, SSRF, Playwright engine & E2E browser tests
```

---

## Security & SSRF Protections
- **Strict URL & DNS Validation** (`apps/core/security.py`): Blocks `file://`, `ftp://`, `javascript:`, `data:`, embedded credentials, `localhost`, `.local`, `.internal`, cloud metadata (`169.254.169.254`, `metadata.google.internal`), loopback, private, link-local, CGNAT, and IPv4-mapped IPv6 addresses.
- **Playwright Request Interception**: Inspects every subresource request and HTTP redirect via `context.route("**/*", ...)` to block DNS-rebinding or redirect SSRF attacks.
- **Authenticated Media Access**: Images and thumbnails are served through permission-checked Django endpoints (`screenshot.user == request.user`) with `X-Content-Type-Options: nosniff`.
- **Upload & Pixel-Bomb Guardrails**: Verifies image magic bytes with Pillow and enforces `MAX_IMAGE_PIXELS` and file size limits.

---

## Setup & Installation

### 1. Prerequisites
- Python 3.11+ (tested on Python 3.13)
- PostgreSQL 14+ (running locally or remotely)
- Playwright Chromium browser (`playwright install chromium`)
- Optional: Redis (for Celery distributed background capture workers)

### 2. Install Dependencies
```bash
python -m venv .venv
# Windows PowerShell:
.\.venv\Scripts\Activate.ps1
# macOS / Linux:
# source .venv/bin/activate

pip install -r requirements.txt
playwright install chromium
```

### 3. Configure Environment & PostgreSQL
Copy `.env.example` to `.env` and update your secret key and PostgreSQL credentials:
```bash
cp .env.example .env
```
Create the PostgreSQL database:
```sql
CREATE DATABASE snapforge_db;
```
Ensure `.env` has valid `DJANGO_SECRET_KEY`, `DB_NAME`, `DB_USER`, `DB_PASSWORD`, `DB_HOST`, and `DB_PORT`.

### 4. Run Database Migrations
```bash
python manage.py migrate
python manage.py createsuperuser  # optional admin user
```

### 5. Start the Development Server
```bash
python manage.py runserver 127.0.0.1:8000
```
Open `http://127.0.0.1:8000` in Chrome/Edge, create an account, and start capturing!

*(Optional)* To run Celery + Redis instead of the built-in concurrent thread executor, set `USE_CELERY=True` in `.env` and start:
```bash
celery -A config worker -l info
```

---

## Installing the Chrome Extension (Developer Mode)
1. Open Google Chrome and visit `chrome://extensions`.
2. Toggle **Developer mode** ON (top-right).
3. Click **Load unpacked** and select the `chrome_extension/` directory inside this repository.
4. Open the SnapForge web app -> navigate to **Chrome Extension** in the sidebar -> copy your **Extension API Token**.
5. Click the SnapForge extension icon in Chrome -> open Settings (`⚙`) -> paste your Server URL (`http://127.0.0.1:8000`) and API Token -> click **Test Connection** -> **Save Settings**.

---

## Running Automated Tests
```bash
# Run full test suite (SSRF, API, stitching, exports, Playwright capture engine, E2E UI)
python -m pytest tests/ -v

# Run tests directly against PostgreSQL configured in .env:
USE_POSTGRES_IN_TESTS=1 python -m pytest tests/ -v
```

---

## Production Deployment Guide
1. Set `DJANGO_DEBUG=False` and generate a cryptographically strong `DJANGO_SECRET_KEY`.
2. Configure `DJANGO_ALLOWED_HOSTS` and `CSRF_TRUSTED_ORIGINS` to your HTTPS domain(s) (required for browser `getDisplayMedia` and `ClipboardItem` APIs in production).
3. Collect static files:
   ```bash
   python manage.py collectstatic --noinput
   ```
4. Serve behind HTTPS (Nginx / Caddy reverse proxy) using Gunicorn + Redis + Celery:
   ```bash
   gunicorn config.wsgi:application --bind 0.0.0.0:8000 --workers 4 --timeout 120
   celery -A config worker -l info --concurrency 3
   ```
5. Store `media/` on persistent storage (or S3-compatible storage) with regular backups of PostgreSQL and media assets.
