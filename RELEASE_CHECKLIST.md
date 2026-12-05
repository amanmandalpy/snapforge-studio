# SnapForge Studio — Release Checklist (`RELEASE_CHECKLIST.md`)

Final pre-handover readiness verification for **SnapForge Studio v1.0.0**.

---

## A. Application & Quality Engineering Verification (Completed in Repo)

- [x] **Codebase Audit:** Inspected all Python apps (`core`, `accounts`, `screenshots`, `capture_engine`, `image_editor`, `api`), JS ES modules (`app.js`, `api.js`, `capture.js`, `smart_viewer.js`, `area_selector.js`, `editor.js`, `history.js`), CSS stylesheets, Chrome Extension MV3 (`chrome_extension/`), and container/deploy manifests.
- [x] **Native Resolution & HD Readability:**
  - Lossless PNG scroll-frame capture (`frame_N.png`) active in `capture.js`
  - Dark-theme horizontal gutter detection fixed in `apps/capture_engine/paginator.py` (`find_clean_gutter_cut_y`)
  - Mandatory 1920/2048px shrinkage removed; optional `<=2048px` fit preserved cleanly
  - Mode A (Continuous), Mode B (Boundary-Aware Sequential Parts + outside `Part 1/N` labels), Mode C (`2–5` columns + composite width warning) verified
- [x] **Smart Viewer & Non-Destructive Enhancement:**
  - Tiled `ImageBitmap` viewport `<canvas>` renderer (`SmartImageViewer`), zoom (`Fit`, `100%`–`400%`, `Reset`), cursor-anchored wheel zoom, drag pan, Fullscreen Preview, Area Selector zoom, and luminance Text Clarity Enhancer verified in Chromium E2E tests
- [x] **UI/UX Polish & Error Handling:**
  - Logical Capture Studio layout (Onboarding, Section 1 & 3 Webpage/Manual Scroll, Section 2 Desktop/Window, Section 4 Area Selection, Section 5 Viewer, Section 6 Export & Download)
  - Offline detection banner, retry error safety, storage quota guard (`HTTP 507`), custom `403`/`404`/`500` templates, sanitized non-debug errors
- [x] **Automated QA & Django Checks:**
  - `python -m pytest tests/ -v`: **84 / 84 passed** (`0` failed, `0` skipped)
  - `python manage.py check --deploy` (`DJANGO_DEBUG=False`, `SECURE_SSL_REDIRECT=True`): **0 issues**
  - `python manage.py verify_environment`: **Database OK, Media Writable, Playwright Chromium v145.0.7632.6 OK**

---

## B. Production Infrastructure & Documentation Artifacts (Delivered in Repo)

- [x] `SERVERUPLOAD.md` (All 27 deployment sections covering AWS EC2 + GCP Compute Engine Ubuntu 24.04)
- [x] `deploy/nginx/snapforge.conf` (HTTPS TLS proxy, 300s read timeout, 60MB body limit, `/static/` serving, unexposed media directories)
- [x] `deploy/systemd/snapforge.service` (`--worker-class gthread --workers 1 --threads 8` process affinity for interactive Mode B, `MemoryMax=3G`, non-root `snapforge` user)
- [x] `deploy/scripts/backup.sh` & `deploy/scripts/restore.sh` (PostgreSQL `pg_dump`/`pg_restore` + `/media` + `/Screenshots` archive/restore)
- [x] `Dockerfile`, `docker-compose.yml`, `Procfile`, `.env.example` synced
- [x] `SECURITY_REVIEW.md`, `TEST_REPORT.md`, `USER_GUIDE.md`, `CHANGELOG.md` created

---

## C. Human / Cloud Owner Actions Required Before Live Go-Live

These actions depend on the client/owner's cloud accounts, DNS registrar, or external store approvals and cannot be executed from a local development repository:

- [ ] Provision **AWS EC2 (`t3.medium+`)** or **GCP Compute Engine (`e2-medium+`)** Ubuntu 24.04 server with static public IP (`OWNER_SUPPLIED_PUBLIC_IP`)
- [ ] Point domain A record (`OWNER_SUPPLIED_DOMAIN`) to server IP
- [ ] Populate `/opt/snapforge/.env` (`DJANGO_SECRET_KEY`, `DB_PASSWORD`, `DJANGO_ALLOWED_HOSTS`, `CSRF_TRUSTED_ORIGINS`)
- [ ] Run PostgreSQL setup, `playwright install chromium` + `playwright install-deps chromium`, `migrate`, `collectstatic`, and `createsuperuser` per `SERVERUPLOAD.md`
- [ ] Issue TLS certificate via `sudo certbot --nginx -d OWNER_SUPPLIED_DOMAIN`
- [ ] Verify production `/health/` and run Playwright smoke capture on the live Ubuntu Linux host
- [ ] *(Optional for public distribution)* Zip `chrome_extension/` and submit to Chrome Web Store (or distribute unpacked for internal client use via `chrome://extensions`)
