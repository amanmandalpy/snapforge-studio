# SnapForge Studio — Application & Infrastructure Security Review

**Scope:** Full-stack Django application (`apps/`, `config/`), frontend JavaScript (`static/js/`), Manifest V3 Chrome Extension (`chrome_extension/`), Chromium capture sandbox (`apps/capture_engine/`), and deployment configuration (`deploy/`, `Dockerfile`, `docker-compose.yml`).

---

## 1. Security Controls Implemented & Verified

| Security Domain | Controls Implemented | Source Locations |
|---|---|---|
| **SSRF & Cloud Metadata Defense** | `validate_target_url()` enforces `http://`/`https://` schemes, rejects embedded credentials and control chars, blocks loopback (`localhost`, `127.0.0.1`, `::1`, `::ffff:127.0.0.1`), RFC 1918 private subnets, link-local / AWS & GCP metadata (`169.254.169.254`, `metadata.google.internal`, `fd00:ec2::/32`), `.internal`/`.local`/`.localhost`/`.arpa` suffixes, and DNS-resolved private IPs. | `apps/core/security.py` |
| **Playwright Network & Sandbox Isolation** | Headless Chromium attaches `context.route("**/*", ssrf_route_handler)` checking every subresource & post-redirect `page.url` against `validate_browser_subresource_url()`, grants zero permissions (`context.grant_permissions([])`), disables file downloads (`accept_downloads=False`), disables background networking & WebRTC UDP IP leaks (`--force-webrtc-ip-handling-policy=disable_non_proxied_udp`). | `apps/capture_engine/playwright_engine.py` |
| **Authentication & Brute-Force Protection** | Session + DRF Token authentication required across all APIs (`IsAuthenticated`); login and registration enforce IP + username 5-minute sliding rate limits (`AUTH_RATE_LIMIT_PER_5MIN=25` -> HTTP `429`), cache-busting `Cache-Control: no-store` on auth views, and Django password validators (min length 8, common password checks). | `apps/accounts/views.py`, `config/settings.py` |
| **User Data Isolation (IDOR Prevention)** | All `Screenshot`, `CaptureJob`, paginated `/pages/`, `/image/`, `/thumbnail/`, `/download/`, `/edit/`, `/enhance/`, `/transform/`, and `ManualCaptureSession` operations filter strictly on `user=request.user` (`IsOwner`). Media folders are never directly exposed by Nginx without Django authentication. | `apps/api/views.py`, `apps/api/permissions.py`, `deploy/nginx/snapforge.conf` |
| **XSS & Content Security Policy** | Dashboard bootstrap JSON renders via Django's XSS-safe `{{ app_bootstrap|json_script:"appBootstrapData" }}` (never raw `\|safe`). Errors render via `.textContent`; metadata uses `escapeHtml()`. Strict CSP enforces `default-src 'self'; script-src 'self'; object-src 'none'; frame-ancestors 'self'; form-action 'self'`, alongside `X_FRAME_OPTIONS = "DENY"` and `Cross-Origin-Opener-Policy: same-origin`. | `apps/core/middleware.py`, `apps/core/views.py`, `templates/dashboard/index.html`, `static/js/history.js` |
| **Upload, Magic-Byte & Traversal Protection** | Uploaded & stitched images undergo Pillow format verification (`PNG`, `JPEG`, `WEBP`), dimension/byte caps, and `DecompressionBombError` protection (`MAX_SAFE_PIXELS`). User filenames go through `sanitize_filename()`. Paginated directories enforce strict regex (`^Capture_\d{3,6}$`) + path resolution containment (`relative_to`). | `apps/core/security.py`, `apps/capture_engine/paginator.py` |
| **Storage Quota & Information Disclosure Guards** | `ensure_sufficient_storage()` guards disk exhaustion (`HTTP 507`); `health_check` masks raw DB exceptions behind `"unavailable"` when `DEBUG=False`; API/Playwright/Manual error handlers sanitize unexpected internal exceptions when `DEBUG=False`; custom `403.html`, `404.html`, `500.html` templates prevent debug leakage. | `apps/core/security.py`, `apps/core/exceptions.py`, `apps/core/views.py`, `apps/api/views.py`, `templates/403.html`, `404.html`, `500.html` |
| **Orphaned Media Cleanup** | `post_delete` signal on `Screenshot` deletes image, thumbnail, and unreferenced `Screenshots/Capture_XXX/` folders safely. | `apps/screenshots/models.py` |
| **Secrets & Production TLS Configuration** | `DEBUG=False` raises `ImproperlyConfigured` if `DJANGO_SECRET_KEY` is missing; HTTPS HSTS (`31536000s` + preload), `SESSION_COOKIE_SECURE`, `CSRF_COOKIE_SECURE`, `SESSION_COOKIE_HTTPONLY=True`, `MemoryMax=3G`, and non-root execution (`snapforge` user in systemd & `Dockerfile`). | `config/settings.py`, `Dockerfile`, `deploy/systemd/snapforge.service` |

---

## 2. Deployment & Operational Security Checklist

While application defenses are complete in code, operators must ensure these environment controls during deployment:
1. Run with `DJANGO_DEBUG=False` and a unique 50+ character `DJANGO_SECRET_KEY` via `.env` (`chmod 600`).
2. Terminate TLS (HTTPS) at Nginx (Let's Encrypt Certbot) or AWS ALB / GCP Load Balancer so `X-Forwarded-For` and `X-Forwarded-Proto` are set strictly by the trusted reverse proxy.
3. Keep PostgreSQL (`5432`), Gunicorn (`127.0.0.1:8000`), and optional Redis (`6379`) inaccessible from public security groups/firewalls.
4. Keep `/opt/snapforge/media` and `/opt/snapforge/Screenshots` unexposed in Nginx location blocks so all reads enforce Django ownership checks.
5. Note on `CSRF_COOKIE_HTTPONLY = False` (`config/settings.py`): required intentionally so `apiFetch()` (`static/js/api.js`) can read the `csrftoken` cookie into the `X-CSRFToken` header on same-origin `POST`/`PATCH`/`DELETE` requests. Mitigated against token theft by strict CSP (`script-src 'self'`), `SameSite=Lax`, and XSS output encoding.
