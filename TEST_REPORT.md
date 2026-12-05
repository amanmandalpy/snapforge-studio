# SnapForge Studio — Test Report (`TEST_REPORT.md`)

**Execution Environment:** Windows (`win32`), Python `3.13.17`, Django `5.2.5`, `config.settings_test`, Playwright Chromium `v145.0.7632.6`.  
**Full Suite Result:** **84 passed, 0 failed, 0 skipped** in `189.00s` (`0:03:08`) via `python -m pytest tests/ -v`.

---

## 1. Test Coverage Breakdown by Suite

| Test Module | Tests Executed | Status | Scope Verified |
|---|---|---|---|
| `tests/test_capture_engine.py` | 6 | 6 PASSED | Ultra-long scroll stitch, sticky header freeze/restore, native `full_page=True`, nested scroll containers, infinite-scroll guardrail partial marking, Pause/Resume/Cancel controls, SSRF redirect blocking |
| `tests/test_chrome_like_scroll_modes.py` | 5 | 5 PASSED | Mode A 50+ viewport continuous PNG, Mode B manual scroll/drag/keyboard session (window & internal element), Manual REST API lifecycle, Dashboard manual modal Chromium E2E, Extension manual content script & stitcher math |
| `tests/test_paginated_capture_engine.py` | 6 | 6 PASSED | Zero-overlap card/gutter pagination (`1`, `5`, `11` nested, `50`, `100` pages), gutter alignment across dark/light rows |
| `tests/test_scroll_stitching.py` | 2 | 2 PASSED | Exact seam overlap dedupe, `max_height` truncation guardrail |
| `tests/test_visual_scroll_stitching.py` | 6 | 6 PASSED | Native window visual scroll stitching with fixed header/sidebar, gap detection, cursor/focus ignore, false-card match rejection, fast scroll (`<= 80%` viewport), `/api/captures/stitch-frames/` save & area preview |
| `tests/test_image_editor_and_exports.py` | 2 | 2 PASSED | Mode A PNG/JPG, continuous & multipage PDF dimensions, `PNG_GRID`/`JPG_GRID`, `ZIP_PAGES` & `ZIP_SHEETS`, `?page=N` & `?sheet=N` & `?layout=combined/grid` endpoints, non-destructive Pillow transforms |
| `tests/test_models_and_api.py` | 5 | 5 PASSED | Auto-provisioned `UserPreferences` & DRF Token, auth enforcement, Extension ping/upload/token rotation, search/sort/rename/delete cleanup, SSRF URL gate on capture start |
| `tests/test_production_and_copy_clarity.py` | 3 | 3 PASSED | 1:1 native HD widescreen layout & page boxes, CSP/`Permissions-Policy`/`COOP` headers, `json_script` XSS defense, login brute-force `HTTP 429`, `Capture_XXX` delete cleanup, `#areaSelectorModal` `Use Full Page` & `Copy Full Page` Chromium E2E |
| `tests/test_hd_readability_system.py` | 3 | 3 PASSED | All 8 HD readability scenarios: `1440×900` & `2560×1440` Mode A preservation, `2048px` optional (non-mandatory) cap, `1280×18000` tiled `SmartImageViewer` GPU-bounded zoom (`150%`–`400%`, drag pan, wheel zoom, fullscreen), `1366×7600` Installed Apps gutter-safe Mode B split + `Part 1/N` outside header, non-destructive Text Clarity Enhancement, lossless PNG visual stitch, Mode C `2..5` columns + warning banner, Area `200%` zoomed crop |
| `tests/test_release_handover_suite.py` | 2 | 2 PASSED | Cross-user IDOR isolation on all screenshot endpoints (`edit`, `enhance`, `transform`, `download`, `image`, `pages`), `/health/` DB error masking in `DEBUG=False`, `Cache-Control: no-store` on login, Storage Quota `HTTP 507` guard, Chromium E2E onboarding dismissal persistence, offline banner toggle, quick exports (`PDF`/`ZIP`/`PNG_GRID`), grid view toggle, shortcuts modal, Advanced Options drawer, and Sign Out session revocation |
| `tests/test_e2e_playwright_ui.py` | 6 | 6 PASSED | Full Dashboard workflow (`register` -> Mode 1 auto capture -> Mode 2 Screen + Scrolling Window -> Zoom -> Clipboard -> Downloads -> Mode 3 Area URL/Workspace/Local -> Editor -> History/Compare/Extension/Settings -> Dark/Light Theme), Ultra-tall Copy Studio sheets & reader view, Chrome Extension manifest, assets, stitcher math, and content overlay |
| `tests/test_ssrf_and_security.py` | 38 | 38 PASSED | Safe/unsafe IPs (`localhost`, `127.0.0.1`, RFC 1918, `169.254.169.254`, IPv6 `::1`, `::ffff:127.0.0.1`, `fd00:ec2::254`, CGNAT), schemes (`file://`, `ftp://`, `javascript:`, `data:`), DNS rebinding/private IP blocking, subresource checks, filename path traversal, uploaded image magic-byte & dimension limits |

---

## 2. Deployment & Environment Validation Checks

| Check Command | Result |
|---|---|
| `python manage.py check --deploy` (`DJANGO_DEBUG=False`, `SECURE_SSL_REDIRECT=True`) | `System check identified no issues (0 silenced).` |
| `python manage.py verify_environment` | `Database OK (django.db.backends.sqlite3)`, `Media directory writable`, `Playwright Chromium OK (v145.0.7632.6)` |

---

## 3. Known Environment Boundaries & Notes
1. Local test execution ran against Windows SQLite (`config/settings_test.py`) with local Chromium (`v145.0.7632.6`); production PostgreSQL connection, Ubuntu `playwright install-deps chromium`, Nginx TLS, and Chrome Extension production domain sync require execution on the live cloud Ubuntu server documented in `SERVERUPLOAD.md`.
2. Automated tests verify mocked `getDisplayMedia` capture streams in headless Chromium (`test_e2e_playwright_ui.py`); interactive OS picker UI flows rely on desktop Chrome/Edge HTTPS context.
