# SnapForge Studio — Cloud Deployment (AWS & GCP) & Interview Guide

This guide covers deploying **SnapForge Studio** securely to **Google Cloud** or **AWS**, plus a plain-English architecture & security walkthrough for technical interviews.

---

## 1. Before You Upload to AWS or Google Cloud

1. Set a strong secret key and `DJANGO_DEBUG=False` in production environment variables (never commit `.env`):
   ```bash
   python -c "import secrets; print(secrets.token_urlsafe(50))"
   ```
2. Configure allowed domains and HTTPS origins:
   - `DJANGO_ALLOWED_HOSTS=your-app.run.app,your-domain.com`
   - `CSRF_TRUSTED_ORIGINS=https://your-app.run.app,https://your-domain.com`
   - `SESSION_COOKIE_SECURE=True`, `CSRF_COOKIE_SECURE=True`
3. Attach persistent storage for `/app/media` and `/app/Screenshots` (EFS on AWS ECS, Filestore/GCS FUSE on GCP, or attached volume on EC2) and a managed PostgreSQL database (`DATABASE_URL` or `DB_HOST` + `DB_SSLMODE=require`).

---

## 2. Deploy to Google Cloud Run (Recommended GCP Flow)

Playwright + Chromium needs ~2 GB RAM in Cloud Run:

```bash
# 1. Authenticate & set project
gcloud auth login
gcloud config set project YOUR_GCP_PROJECT_ID

# 2. Build & push Docker image to Artifact Registry
gcloud builds submit --tag gcr.io/YOUR_GCP_PROJECT_ID/snapforge-studio

# 3. Deploy to Cloud Run (with Cloud SQL PostgreSQL connection)
gcloud run deploy snapforge-studio \
  --image gcr.io/YOUR_GCP_PROJECT_ID/snapforge-studio \
  --platform managed \
  --region asia-south1 \
  --memory 2Gi \
  --cpu 2 \
  --timeout 300 \
  --allow-unauthenticated \
  --set-env-vars "DJANGO_DEBUG=False,DJANGO_ALLOWED_HOSTS=.run.app,CSRF_TRUSTED_ORIGINS=https://*.run.app" \
  --set-secrets "DJANGO_SECRET_KEY=snapforge-secret:latest,DATABASE_URL=snapforge-db-url:latest"
```

Verify health endpoint: `GET https://<your-cloud-run-url>/health/` -> `{"status": "healthy", "database": "ok"}`.

---

## 3. Deploy to AWS (EC2 Docker Compose OR ECS Fargate + RDS)

### Option A: Single AWS EC2 (Ubuntu 24.04) with Docker Compose
```bash
cp .env.example .env
# Edit .env with strong DJANGO_SECRET_KEY, DB_PASSWORD, and EC2 public domain/IP
docker compose up -d --build
docker compose exec web python manage.py createsuperuser
```
Put **Nginx** or **AWS Application Load Balancer (ALB)** in front for TLS (`https://`), forwarding port `443 -> 8000` (health check path: `/health/`).

### Option B: AWS ECS Fargate + Amazon RDS PostgreSQL + EFS
1. Push the image from `Dockerfile` to **Amazon ECR**.
2. Create an **ECS Task Definition** (`2 vCPU`, `4096 MB` RAM) mounting **Amazon EFS** at `/app/media` and `/app/Screenshots`.
3. Set `DJANGO_SECRET_KEY` and `DATABASE_URL` via **AWS Secrets Manager**.
4. Point the ALB Target Group health check at `/health/` (`200 OK`).

---

## 4. Security Defenses (Hacker Attack Prevention)

| Threat | How SnapForge Defends Against It | Module |
|---|---|---|
| **SSRF & Cloud Metadata Theft** | Blocks `file://`, `ftp://`, `javascript:`, embedded credentials, `localhost`, `.internal`, `169.254.169.254`, private subnets, IPv6-mapped IPv4, AND intercepts every Chromium subresource & HTTP redirect via `context.route("**/*", ...)`. | [security.py](file:///e:/ai_website/whole_page_screenshot/apps/core/security.py), [playwright_engine.py](file:///e:/ai_website/whole_page_screenshot/apps/capture_engine/playwright_engine.py) |
| **XSS & Template Injection** | Uses Django's `json_script` (never raw `|safe`), strict `Content-Security-Policy` (`script-src 'self'`), `escapeHtml()`, and `.textContent` for error rendering. | [middleware.py](file:///e:/ai_website/whole_page_screenshot/apps/core/middleware.py), [views.py](file:///e:/ai_website/whole_page_screenshot/apps/core/views.py) |
| **Brute-Force / DoS** | Auth login/register rate limiting (`HTTP 429`), DRF throttles (`capture: 25/min`, `upload: 40/min`), Chromium permission denial (`grant_permissions([])`), WebRTC UDP leak disabled. | [views.py](file:///e:/ai_website/whole_page_screenshot/apps/accounts/views.py), [settings.py](file:///e:/ai_website/whole_page_screenshot/config/settings.py) |
| **Decompression Bombs & Path Traversal** | Verifies image magic headers with Pillow, enforces pixel/byte caps (`MAX_SAFE_PIXELS`), and strips path traversal (`../`) using `sanitize_filename` + strict regex on `Capture_XXX` folders. | [security.py](file:///e:/ai_website/whole_page_screenshot/apps/core/security.py), [paginator.py](file:///e:/ai_website/whole_page_screenshot/apps/capture_engine/paginator.py) |
| **IDOR (Broken Access Control)** | Every screenshot, page slice, job, and manual capture session filters strictly by `user=request.user` (`IsOwner`). Media files are never exposed anonymously. | [views.py](file:///e:/ai_website/whole_page_screenshot/apps/api/views.py), [permissions.py](file:///e:/ai_website/whole_page_screenshot/apps/api/permissions.py) |
| **Container Root Escapes** | Production `Dockerfile` builds and runs under an unprivileged `snapforge` user. | [Dockerfile](file:///e:/ai_website/whole_page_screenshot/Dockerfile) |

---

## 5. Architecture Walkthrough for Interviews

- **`apps/core/`**: Security utilities (`validate_target_url`, `validate_uploaded_image`), HTTP CSP/Permissions headers (`SecurityHeadersMiddleware`), health check (`/health/`), and workspace dashboard view.
- **`apps/capture_engine/`**:
  - `playwright_engine.py`: Headless Chromium full-page & auto-scroll capture, asset/font waiting, sticky header freezing.
  - `interactive_session.py`: Real-time stateful Chromium session for Mode B Manual Scroll & Drag (`Start`, `Scroll`, `Capture View`, `Pause`, `Resume`, `Reset`, `Cancel`, `Finish`).
  - `stitcher.py` & `visual_stitcher.py`: NumPy MSE/SAD overlap alignment so consecutive scrolled captures stitch with zero duplicated rows or gaps.
  - `paginator.py`: Zero-overlap boundary-aware splitting into `Screenshots/Capture_XXX/Page_NNN.png` + `capture_manifest.json` + automatic folder cleanup on delete.
- **`apps/screenshots/`**: `Screenshot` & `CaptureJob` ORM models, crisp widescreen/single-page clipboard rendering, and `PNG`, `JPG`, `PDF`, `ZIP` exporters.
- **`apps/image_editor/`**: Server-side Pillow crop, resize, rotate, flip, and blur redaction alongside the HTML5 Canvas editor.
- **`apps/api/`**: Clean DRF REST API powering the web studio and Manifest V3 Chrome Extension (`chrome_extension/`).
