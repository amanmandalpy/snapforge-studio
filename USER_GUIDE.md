# SnapForge Studio — User Guide

Welcome to **SnapForge Studio**, a full-page, interactive scroll, desktop window, and high-resolution area screenshot studio built for crisp technical, documentation, and application captures.

---

## Getting Started

1. **Create an Account / Sign In:** Open the web app (`/accounts/login/` or `/accounts/register/`) to access your private workspace and history.
2. **Quick Start Guide:** On your first login, the 3-step Quick Start card explains the workflow. Click **Dismiss** anytime to hide it permanently in your browser.
3. **Requirements for Desktop Screen Capture & One-Click Copy:** Access SnapForge over `https://` (production) or `http://localhost:8000` (local) in Chrome or Microsoft Edge so OS screen-sharing and direct PNG clipboard permissions are available.

---

## Capture Modes

### 1. Webpage Capture (Automatic Full Page)
1. Enter a public `http://` or `https://` URL in **1. Webpage & Manual Scrolling Capture**.
2. Choose a viewport preset (**Desktop 1440×900**, **Full HD 1920×1080 2x**, **Tablet**, **Mobile**, or **Custom**) and **PNG (Lossless HD)** or **JPG**.
3. *(Optional)* Click **Advanced Options ▾** to pick a capture engine (`Smart Auto`, `Paginated Auto-Scroll 2x HD`, `Playwright Full Page`, or `Auto Scroll & Stitch`), toggle sticky-header freezing, lazy-image loading, Retina 2x scaling, or adjust scroll/duration caps.
4. Click **Capture Full Page** (or press `Ctrl + Enter`). Use **Pause / Resume / Restart / Cancel / Retry** in the live progress panel.

### 2. Manual Scrolling Capture (Interactive Browser Control)
1. Enter your URL and click **Start Scrolling Capture (Manual)**.
2. Inside the interactive viewport modal:
   - Scroll using your **mouse wheel**, drag the **right scrollbar thumb**, or click **Page Down ↓** / **Drag to Bottom ⤓**.
   - Use **Capture Current View**, **Pause Capture**, **Resume Capture**, **Reset Capture**, **Cancel Capture**, or toggle **Auto-capture on scroll**.
3. Click **Finish Capture** to stitch every captured slice seamlessly without duplicates.

### 3. Desktop & Window Capture (Native Apps & Monitors)
1. Under **2. Desktop & Window Capture**, select a target (`Screen / Monitor`, `Application Window`, or `Browser Tab`) and **PNG**.
2. **Capture Screen / Window:** Takes an immediate single-frame capture via Chrome/Edge's screen picker.
3. **Scrolling Window Capture (Auto-Stitch):** Ideal for long desktop windows (e.g., Windows 11 Installed Apps, Settings, IDEs). Share the window, scroll down steadily through the app list (use **Capture Current View**, **Pause/Resume**, or **Reset** in the session bar or floating PiP mini-HUD), then click **Finish Capture**.

### 4. Area Selection (Crop or 1-Click Full Page)
Choose any source under **4. Area Selection**:
- **Select on URL**, **Select Area on Current Workspace**, **Select Area on Current Preview**, **Select Area from Screen / Window**, **Scrolling Window → Select Area**, or **Load Local Image & Select Area**.
- Inside the Area Selector modal:
  - Use **Fit / 100% / 200%** zoom to inspect small text before dragging.
  - **Drag** to draw a selection box (drag inside to move, drag 8 handles to resize) and click **Confirm Selection**.
  - **Or skip dragging:** Click **Use Full Page** to save the entire image cleanly, or **Copy Full Page** (selecting *1:1 Composite*, *Single Continuous PNG*, or *Optional <=2048px Fit*) to save and copy directly to clipboard!

---

## Screenshot Viewer & Optional Clarity Enhancement (Section 5)

- **Fit Screen (Default):** Displays the full width cleanly; native source pixels remain 100% untouched.
- **Zoom Controls:** Click **100%**, **150%**, **200%**, **300%**, **400%**, **+ / −**, **Reset**, or press **Ctrl + Mouse Wheel** (or toggle **Wheel Zoom**) to zoom centered on your cursor. Drag anywhere on the canvas to pan.
- **Fullscreen Preview:** Click **Fullscreen** for an expanded distraction-free canvas viewer.
- **Text Clarity ▾ (Optional Non-Destructive):** Adjust **Sharpness**, **Contrast**, **Brightness**, **Edge-Safe Denoise**, or click **Text Clarity Preset**. Enhancements affect only the viewer preview and new copies/downloads (**Save Enhanced Copy**) — original pixels are never overwritten and missing details are never invented.

---

## Copy, Export & Download (Section 6)

- **Mode A (`PNG`):** Exports the complete single continuous image at full native 1:1 resolution.
- **Mode B (`ZIP_PAGES` & `Multi-Page PDF`):** Splits ultra-tall screenshots into sequential parts at clean horizontal row/card gutters without slicing text lines. Toggle **Part 1/N Labels** to include headers outside the content.
- **Mode C (`PNG_GRID` / `JPG_GRID`):** Arranges tall captures into **2–5 user-selectable columns** at native pixel width (with an explicit warning if combined width exceeds 2600px; optional `<=2048px` scaling stays unchecked by default).
- **Copy Tools (`Copy Screenshot`, `Copy All Together`, `Copy Sections 1..N`):** Copy high-clarity sections or combined sheets straight to your clipboard for ChatGPT, docs, or messaging apps.

---

## History, Compare, Settings, Editor & Chrome Extension

- **History:** Search by filename or URL, filter by capture mode, sort newest/oldest, rename, copy, download, edit, or delete (with confirmation).
- **Compare:** Side-by-side or interactive wipe-slider comparison between any two screenshots.
- **Built-in Editor:** Non-destructive crop, resize, rotate 90°, flip, text, rectangles, arrows, freehand pen, privacy blur/redaction, undo/redo, reset, download, or save copy/overwrite.
- **Settings:** Save default theme (**Dark / Light Mode**), format, quality, viewport, scroll distance, and capture behaviors.
- **Chrome Extension:** Install unpacked from `chrome_extension/`, copy your token from **Chrome Extension**, enter your server URL (`http://127.0.0.1:8000` or your HTTPS domain), approve the browser host prompt, and test/sync directly from any tab.

---

## Keyboard Shortcuts

- `Ctrl + Enter` — Start Webpage URL Capture
- `Ctrl + Shift + C` — Copy Active Screenshot
- `Ctrl + Shift + S` — Download Active Screenshot
- `Ctrl + Mouse Wheel` — Smooth Zoom Toward Cursor
- `?` — Open Keyboard Shortcuts Dialog
- `Esc` — Cancel Active Capture / Close Active Modal
