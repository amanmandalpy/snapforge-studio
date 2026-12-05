# SnapForge Studio — Production Server Deployment Guide (`SERVERUPLOAD.md`)

Complete deployment, hardening, operations, backup, and client handover manual for **SnapForge Studio** on **Ubuntu 24.04 LTS** using **Nginx + Gunicorn + PostgreSQL + Playwright Chromium** (or **Docker Compose**), with separate step-by-step instructions for **Amazon Web Services (AWS)** and **Google Cloud Platform (GCP)**.

> **Important Security Note on Placeholders:** Any token marked `OWNER_SUPPLIED_*` or `REPLACE_WITH_*` must be supplied by the cloud account owner via secure environment configuration (`.env` / Secret Manager) and never committed to Git.

---

## 1. Project Architecture

- **Framework:** Python / Django `5.2.5` (`config.settings`, `config.wsgi:application`, `config.urls`)
- **Modular Django Apps:**
  - `apps/core/` — Dashboard UI (`dashboard_view`), health probe (`/health/`), `SecurityHeadersMiddleware`, `DevNoCacheMiddleware`, SSRF/upload/storage security (`security.py`), exception formatting (`exceptions.py`), and `verify_environment` management command.
  - `apps/accounts/` — Registration, login/logout with cache-backed rate limiting (`AUTH_RATE_LIMIT_PER_5MIN`), `UserPreferences`, automatic DRF API `Token` provisioning.
  - `apps/screenshots/` — `Screenshot` & `CaptureJob` models (`models.py`), `save_screenshot_from_bytes` & `PNG`/`JPG`/`PDF`/`ZIP_PAGES`/`ZIP_SHEETS`/`PNG_GRID`/`JPG_GRID` exporters (`services.py`), non-destructive luminance clarity enhancer (`enhancer.py`).
  - `apps/capture_engine/` — Headless Chromium engine (`playwright_engine.py`), stateful interactive manual scroll engine (`interactive_session.py`), seamless NumPy stitchers (`stitcher.py`, `visual_stitcher.py`), boundary-aware `Capture_XXX` paginator (`paginator.py`), ThreadPool/Celery dispatcher (`executor.py`, `tasks.py`).
  - `apps/image_editor/` — Server-side Pillow transform & non-destructive edited copy persistence (`services.py`).
  - `apps/api/` — Authenticated REST endpoints (`/api/...`) with owner checks (`IsOwner`), serializer validation, and rate throttles (`capture: 25/minute`, `upload: 40/minute`).
- **Frontend:** Vanilla JS ES Modules (`static/js/app.js`, `smart_viewer.js`, `area_selector.js`, `capture.js`, `editor.js`, `history.js`, `api.js`) + CSS (`static/css/app.css`, `editor.css`), served via `WhiteNoise` / Nginx `/static/` from `staticfiles/`.
- **Chrome Extension:** Manifest V3 unpacked bundle in `chrome_extension/` (`manifest.json`, `background.js`, `offscreen.js`, `content.js`, `popup.js`).
- **Gunicorn Concurrency Note:** Interactive Mode B (`ManualCaptureSessionManager` in `apps/capture_engine/interactive_session.py`) holds live Chromium sessions in process memory. Therefore, deploy Gunicorn with `--worker-class gthread --workers 1 --threads 8 --timeout 300` (preconfigured in `deploy/systemd/snapforge.service`, `Dockerfile`, and `Procfile`).

---

## 2. Server Requirements

| Component | Minimum | Recommended (Production) |
|---|---|---|
| **OS** | Ubuntu 22.04 / 24.04 LTS (64-bit) | **Ubuntu 24.04 LTS** |
| **CPU** | 2 vCPU | **2–4 vCPU** (Playwright + Pillow + NumPy) |
| **RAM** | 2 GB (plus 2 GB swap) | **4 GB RAM** |
| **Disk** | 25 GB SSD | **50+ GB SSD / GP3** (for OS, Chromium, `/media`, `/Screenshots`) |
| **Ports Open Publicly** | `22` (SSH restricted to admin IP), `80` (HTTP redirect), `443` (HTTPS) | Only `80`, `443`, and admin-restricted `22` |
| **Ports Private Only** | `5432` (PostgreSQL), `8000` (Gunicorn on `127.0.0.1`), `6379` (optional Redis) | **Never** expose `5432`, `6379`, or `8000` publicly |

---

## 3. AWS Account Preparation (Option A)

1. Sign in to the **AWS Console** (`OWNER_SUPPLIED_AWS_ACCOUNT`) and select a target region (e.g., `ap-south-1` or `us-east-1`).
2. **Create EC2 Key Pair:** EC2 -> Key Pairs -> Create RSA `.pem` key and store securely (`chmod 400 snapforge-key.pem`).
3. **Create Security Group (`snapforge-web-sg`):**
   - Inbound `SSH (22)` -> Source: **`My IP` only** (`OWNER_SUPPLIED_ADMIN_IP/32`).
   - Inbound `HTTP (80)` -> Source: `0.0.0.0/0` (for Let's Encrypt ACME & redirect to HTTPS).
   - Inbound `HTTPS (443)` -> Source: `0.0.0.0/0`.
   - Do **not** add inbound rules for `5432`, `6379`, or `8000`.
4. **Launch EC2 Instance:**
   - AMI: **Ubuntu Server 24.04 LTS (64-bit x86)**
   - Instance Type: **`t3.medium`** (2 vCPU, 4 GB RAM) minimum recommended.
   - Storage: **`50 GiB gp3`** EBS root volume (enable **Delete on termination: No** for production safety or snapshot policy).
5. **Allocate Elastic IP:** EC2 -> Network & Security -> Elastic IPs -> Allocate -> Associate to instance (`OWNER_SUPPLIED_PUBLIC_IP`).
6. *(Optional)* Create an encrypted **S3 Bucket** for off-server backup archives (`OWNER_SUPPLIED_BACKUP_BUCKET`) and attach a least-privilege IAM Role allowing `s3:PutObject` to that bucket only.

---

## 4. Google Cloud Account Preparation (Option B)

1. Sign in to **Google Cloud Console** (`OWNER_SUPPLIED_GCP_PROJECT_ID`) and verify billing is active.
2. Enable Compute Engine API (`compute.googleapis.com`).
3. **Reserve Static External IP:** VPC Network -> IP addresses -> Reserve external static IPv4 (`OWNER_SUPPLIED_PUBLIC_IP`) in your chosen region (e.g., `asia-south1`).
4. **Configure Firewall Rules:** VPC Network -> Firewall:
   - Ensure `default-allow-http` (`tcp:80`) and `default-allow-https` (`tcp:443`) apply to target tag `snapforge-web`.
   - Restrict SSH (`tcp:22`) source IP ranges to `OWNER_SUPPLIED_ADMIN_IP/32` (or use IAP `35.235.240.0/20`).
   - Never create ingress rules allowing public `tcp:5432` or `tcp:8000`.
5. **Create Compute Engine VM:**
   - Name: `snapforge-prod`
   - Machine type: **`e2-standard-2`** (2 vCPU, 8 GB RAM) or **`e2-medium`** (2 vCPU, 4 GB RAM).
   - Boot Disk: **Ubuntu 24.04 LTS**, `50 GB` Balanced Persistent Disk (`pd-balanced`).
   - Attach the reserved static external IP (`OWNER_SUPPLIED_PUBLIC_IP`) and network tags `http-server`, `https-server`, `snapforge-web`.
6. *(Optional)* Create a private **Cloud Storage Bucket** (`gs://OWNER_SUPPLIED_BACKUP_BUCKET`) for automated backups.

---

## 5. Ubuntu Setup

Run these commands cleanly on either your **AWS EC2** or **GCP Compute Engine** Ubuntu 24.04 host:

```bash
sudo apt-get update && sudo apt-get upgrade -y
sudo apt-get install -y \
  python3 python3-venv python3-pip \
  nginx postgresql postgresql-contrib \
  certbot python3-certbot-nginx \
  git curl unzip ufw build-essential libpq-dev
```

Create dedicated service user, directories, and 2 GB swap safeguard:

```bash
sudo useradd -r -m -d /home/snapforge -s /bin/bash snapforge
sudo mkdir -p /opt/snapforge /var/log/snapforge /var/www/certbot /var/backups/snapforge
sudo chown -R snapforge:snapforge /opt/snapforge /var/log/snapforge

# Add 2 GB swap safety buffer for peak multi-page captures
sudo fallocate -l 2G /swapfile
sudo chmod 600 /swapfile
sudo mkswap /swapfile
sudo swapon /swapfile
echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab

# Host firewall
sudo ufw default deny incoming
sudo ufw default allow outgoing
sudo ufw allow OpenSSH
sudo ufw allow 'Nginx Full'
sudo ufw --force enable
```

Clone or copy the repository into `/opt/snapforge`:

```bash
sudo -u snapforge git clone <OWNER_SUPPLIED_REPO_URL> /opt/snapforge
# Or upload via rsync/scp from local workstation:
# rsync -avz --exclude='.git' --exclude='venv' --exclude='media' --exclude='Screenshots' ./ ubuntu@OWNER_SUPPLIED_PUBLIC_IP:/tmp/snapforge_src
# sudo rsync -av /tmp/snapforge_src/ /opt/snapforge/ && sudo chown -R snapforge:snapforge /opt/snapforge
```

---

## 6. Docker Installation (Optional Container Deployment Alternative)

If deploying via `Dockerfile` + `docker-compose.yml` instead of native Ubuntu systemd:

```bash
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker "$USER"
newgrp docker

cd /opt/snapforge
cp .env.example .env
# Edit .env with strong secrets, domain, and PostgreSQL password
docker compose up -d --build
docker compose exec web python manage.py migrate --noinput
docker compose exec web python manage.py createsuperuser
docker compose exec web python manage.py verify_environment
```

Put Nginx (Section 12) or AWS ALB / Cloud Load Balancer in front routing `443 -> 127.0.0.1:8000` with `/health/` probes.

---

## 7. PostgreSQL Configuration

Keep PostgreSQL bound strictly to `127.0.0.1` (`listen_addresses = 'localhost'` default in Ubuntu):

```bash
sudo -u postgres psql <<'SQL'
CREATE USER snapforge WITH PASSWORD 'OWNER_SUPPLIED_DB_PASSWORD';
ALTER ROLE snapforge SET client_encoding TO 'utf8';
ALTER ROLE snapforge SET default_transaction_isolation TO 'read committed';
ALTER ROLE snapforge SET timezone TO 'UTC';
CREATE DATABASE snapforge_db OWNER snapforge;
GRANT ALL PRIVILEGES ON DATABASE snapforge_db TO snapforge;
SQL
```

Verify local connection:

```bash
PGPASSWORD='OWNER_SUPPLIED_DB_PASSWORD' psql -h 127.0.0.1 -U snapforge -d snapforge_db -c "SELECT 1;"
```

*(If using AWS RDS or Google Cloud SQL PostgreSQL instead of local Postgres: restrict database security group / private VPC peering to allow only the web VM IP on port `5432`, set `DB_HOST`, and keep `DB_SSLMODE=require`.)*

---

## 8. Environment Variables

Create `/opt/snapforge/.env` (permissions `600`, owned by `snapforge:snapforge`):

```bash
sudo -u snapforge python3 -c "import secrets; print(secrets.token_urlsafe(60))"
```

Paste the generated key and owner values into `/opt/snapforge/.env`:

```ini
DJANGO_SECRET_KEY=OWNER_SUPPLIED_GENERATED_60_CHAR_SECRET
DJANGO_DEBUG=False
DJANGO_ALLOWED_HOSTS=OWNER_SUPPLIED_DOMAIN,www.OWNER_SUPPLIED_DOMAIN,OWNER_SUPPLIED_PUBLIC_IP
CSRF_TRUSTED_ORIGINS=https://OWNER_SUPPLIED_DOMAIN,https://www.OWNER_SUPPLIED_DOMAIN

USE_X_FORWARDED_HOST=True
SECURE_SSL_REDIRECT=True
SESSION_COOKIE_SECURE=True
CSRF_COOKIE_SECURE=True
SECURE_HSTS_SECONDS=31536000
SECURE_HSTS_PRELOAD=True
AUTH_RATE_LIMIT_PER_5MIN=25

DB_ENGINE=django.db.backends.postgresql
DB_NAME=snapforge_db
DB_USER=snapforge
DB_PASSWORD=OWNER_SUPPLIED_DB_PASSWORD
DB_HOST=127.0.0.1
DB_PORT=5432
# Use DB_SSLMODE=require for external RDS/Cloud SQL; omit or set prefer for 127.0.0.1 Unix/loopback Postgres
DB_SSLMODE=prefer

USE_CELERY=False
CAPTURE_MAX_SCROLL_PX=250000
CAPTURE_MAX_DURATION_SEC=300
CAPTURE_MAX_PAGES=250
CAPTURE_MAX_IMAGE_WIDTH=8000
CAPTURE_MAX_IMAGE_HEIGHT=160000
CAPTURE_DEFAULT_TIMEOUT_MS=30000
CAPTURE_WORKER_THREADS=3
MAX_UPLOAD_MB=50
MIN_FREE_STORAGE_MB=50
```

Lock file permissions:

```bash
sudo chmod 600 /opt/snapforge/.env
sudo chown snapforge:snapforge /opt/snapforge/.env
```

---

## 9. Playwright Chromium Installation

Create Python virtualenv, install `requirements.txt`, and install Playwright Chromium + Ubuntu OS shared libraries:

```bash
sudo -u snapforge python3 -m venv /opt/snapforge/venv
sudo -u snapforge /opt/snapforge/venv/bin/pip install --upgrade pip
sudo -u snapforge /opt/snapforge/venv/bin/pip install -r /opt/snapforge/requirements.txt

# Install Chromium browser binary for the snapforge user
sudo -u snapforge /opt/snapforge/venv/bin/playwright install chromium

# Install OS shared system libraries cleanly as root (fonts, NSS, GBM, ATK, GTK libs)
sudo /opt/snapforge/venv/bin/playwright install-deps chromium
```

*(Note: verify `PLAYWRIGHT_BROWSERS_PATH` stays readable by `snapforge` user — installing via `sudo -u snapforge` places binaries cleanly inside `/home/snapforge/.cache/ms-playwright`.)*

---

## 10. Django Production Settings

Settings live in `config/settings.py`:
- `DEBUG = _env_bool("DJANGO_DEBUG", default=False)` (enforces `DJANGO_SECRET_KEY` when `False`).
- `STORAGES["staticfiles"]["BACKEND"]` automatically selects `whitenoise.storage.CompressedManifestStaticFilesStorage` when `DEBUG=False`.
- `SECURE_REDIRECT_EXEMPT = [r"^health/?$"]` keeps ALB / local HTTP `/health/` probes returning `200 OK` even when `SECURE_SSL_REDIRECT=True`.
- `SESSION_COOKIE_HTTPONLY = True`, `SESSION_COOKIE_AGE = 43200`, `X_FRAME_OPTIONS = "DENY"`, `SECURE_REFERRER_POLICY = "same-origin"`, and `apps.core.middleware.SecurityHeadersMiddleware` emits CSP (`script-src 'self'`), `Permissions-Policy` (`display-capture=(self)`), and `Cross-Origin-Opener-Policy: same-origin`.

Verify Django configuration right now:

```bash
cd /opt/snapforge
sudo -u snapforge /opt/snapforge/venv/bin/python manage.py check --deploy
```

Expected output: `System check identified no issues (0 silenced).`

---

## 11. Gunicorn Configuration

Copy the production unit file `deploy/systemd/snapforge.service`:

```bash
sudo cp /opt/snapforge/deploy/systemd/snapforge.service /etc/systemd/system/snapforge.service
sudo systemctl daemon-reload
sudo systemctl enable snapforge
sudo systemctl start snapforge
sudo systemctl status snapforge --no-pager
```

Unit details (`deploy/systemd/snapforge.service`):
- Bound to `127.0.0.1:8000` behind Nginx
- Runs under unprivileged `User=snapforge`
- `--worker-class gthread --workers 1 --threads 8 --timeout 300 --graceful-timeout 30`
- Logs written to `/var/log/snapforge/access.log` and `/var/log/snapforge/error.log`
- `MemoryMax=3G`, `NoNewPrivileges=true`, `PrivateTmp=true`, `ProtectSystem=strict`

---

## 12. Nginx Configuration

Install `deploy/nginx/snapforge.conf` and replace `REPLACE_WITH_DOMAIN` with `OWNER_SUPPLIED_DOMAIN`:

```bash
sudo cp /opt/snapforge/deploy/nginx/snapforge.conf /etc/nginx/sites-available/snapforge
sudo sed -i 's/REPLACE_WITH_DOMAIN/OWNER_SUPPLIED_DOMAIN/g' /etc/nginx/sites-available/snapforge
sudo rm -f /etc/nginx/sites-enabled/default
sudo ln -sf /etc/nginx/sites-available/snapforge /etc/nginx/sites-enabled/snapforge
```

*(Before running Certbot TLS in Section 14, either comment the `443` server block temporarily or let Certbot overwrite cleanly using a minimal HTTP `80` bootstrap block first, test `sudo nginx -t`, and reload Nginx.)*

---

## 13. Domain & DNS Setup

At the domain registrar / AWS Route 53 / Cloud DNS:
1. Create **A Record** `@` (or subdomain `capture`) pointing to `OWNER_SUPPLIED_PUBLIC_IP` (TTL `300s`).
2. *(Optional)* Create **A Record** `www` pointing to `OWNER_SUPPLIED_PUBLIC_IP`.
3. Verify DNS propagation before issuing TLS certificate:
   ```bash
   dig +short OWNER_SUPPLIED_DOMAIN
   ```

---

## 14. HTTPS Setup (Let's Encrypt Certbot)

Once DNS resolves to `OWNER_SUPPLIED_PUBLIC_IP` and Nginx serves port `80`:

```bash
sudo certbot --nginx -d OWNER_SUPPLIED_DOMAIN -d www.OWNER_SUPPLIED_DOMAIN --non-interactive --agree-tos -m OWNER_SUPPLIED_ADMIN_EMAIL
sudo nginx -t && sudo systemctl reload nginx

# Verify automatic renewal timer
sudo systemctl status certbot.timer --no-pager
```

> Why HTTPS is mandatory: Desktop Screen/Window sharing (`navigator.mediaDevices.getDisplayMedia`) and single-click clipboard PNG writing (`navigator.clipboard.write`) only work in browsers under `https://` (or `localhost`).

---

## 15. Static Files

Run `collectstatic` before starting/restarting Gunicorn whenever templates/CSS/JS change:

```bash
cd /opt/snapforge
sudo -u snapforge mkdir -p /opt/snapforge/staticfiles /opt/snapforge/media /opt/snapforge/Screenshots
sudo -u snapforge /opt/snapforge/venv/bin/python manage.py collectstatic --noinput
```

Nginx serves `/static/` directly from `/opt/snapforge/staticfiles/`, backed up by `WhiteNoise`.

---

## 16. Media and Screenshot Storage

- Primary images and thumbnails are saved under `MEDIA_ROOT` (`/opt/snapforge/media/screenshots/<user_id>/<uuid>.png` and `/opt/snapforge/media/thumbnails/<user_id>/...`).
- Zero-overlap paginated `Capture_XXX` folders are saved under `SCREENSHOTS_OUTPUT_DIR` (`/opt/snapforge/Screenshots/Capture_XXX/`).
- Media is **never** exposed publicly by Nginx; every file is streamed strictly via authenticated Django endpoints (`/api/screenshots/<id>/image/` & `/thumbnail/`) enforcing `user=request.user`.
- Ensure disk permissions:
  ```bash
  sudo chown -R snapforge:snapforge /opt/snapforge/media /opt/snapforge/Screenshots
  ```
- Deleting any screenshot automatically removes both its media files and orphaned `Capture_XXX` folder via Django `post_delete` signal in `apps/screenshots/models.py`.

---

## 17. Database Migrations

```bash
cd /opt/snapforge
sudo -u snapforge /opt/snapforge/venv/bin/python manage.py migrate --noinput
sudo -u snapforge /opt/snapforge/venv/bin/python manage.py showmigrations
```

---

## 18. Admin Account Creation

```bash
cd /opt/snapforge
sudo -u snapforge /opt/snapforge/venv/bin/python manage.py createsuperuser
```

Also remember to protect or restrict `/admin/` behind admin-only accounts and strong MFA/passwords. Regular workspace users can register via `/accounts/register/`.

---

## 19. Chrome Extension Production Configuration

1. Open Google Chrome -> go to `chrome://extensions` -> enable **Developer mode**.
2. Click **Load unpacked** -> select the repository's `chrome_extension/` folder. *(To distribute to external client employees via Chrome Web Store, zip `chrome_extension/` and submit for store review.)*
3. Log into `https://OWNER_SUPPLIED_DOMAIN/` -> open **Chrome Extension** tab in the sidebar -> copy the **Extension API Token**.
4. Click the SnapForge Chrome Extension icon -> **⚙ Settings**:
   - **SnapForge Web App URL:** `https://OWNER_SUPPLIED_DOMAIN`
   - **Extension API Token:** paste token
   - Click **Save Settings** -> approve Chrome's optional host permission prompt for `https://OWNER_SUPPLIED_DOMAIN/*` -> click **Test Connection**.

*(Note: Verify `chrome-extension://*` regex in `config/settings.py` lines 216–218 allows extension origin access with Token Auth.)*

---

## 20. Full Deployment Command Summary (Quick Sequence)

```bash
cd /opt/snapforge
sudo -u snapforge /opt/snapforge/venv/bin/python manage.py migrate --noinput
sudo -u snapforge /opt/snapforge/venv/bin/python manage.py collectstatic --noinput
sudo -u snapforge /opt/snapforge/venv/bin/python manage.py verify_environment
sudo -u snapforge /opt/snapforge/venv/bin/python manage.py check --deploy
sudo systemctl restart snapforge
sudo systemctl reload nginx
```

---

## 21. Health Checks

Verify both local WSGI health and public HTTPS proxy:

```bash
# Local loopback Gunicorn check
curl -fsS http://127.0.0.1:8000/health/
# Expected: {"status": "healthy", "database": "ok"}

# Public HTTPS check
curl -fsSI https://OWNER_SUPPLIED_DOMAIN/health/
```

In AWS ALB Target Groups or GCP Load Balancer health checks, set path = `/health/`, protocol = `HTTP` (port `80` or `8000`), expected code = `200`.

---

## 22. Backup and Restore

Scripts are provided in `deploy/scripts/`:

```bash
sudo chmod +x /opt/snapforge/deploy/scripts/backup.sh /opt/snapforge/deploy/scripts/restore.sh

# Run manual backup
sudo /opt/snapforge/deploy/scripts/backup.sh /var/backups/snapforge

# Schedule nightly cron backup at 02:30 UTC
echo "30 2 * * * root /opt/snapforge/deploy/scripts/backup.sh /var/backups/snapforge >> /var/log/snapforge/backup.log 2>&1" | sudo tee /etc/cron.d/snapforge-backup
```

Restore from snapshot:

```bash
sudo /opt/snapforge/deploy/scripts/restore.sh /var/backups/snapforge/20261205_023000
```

*(Recommended: Copy `/var/backups/snapforge` off-server daily to `s3://OWNER_SUPPLIED_BACKUP_BUCKET` via AWS CLI or `gs://OWNER_SUPPLIED_BACKUP_BUCKET` via `gcloud storage rsync`.)*

---

## 23. Monitoring & Log Rotation

- View live Gunicorn application/error logs:
  ```bash
  sudo journalctl -u snapforge -f
  tail -f /var/log/snapforge/error.log /var/log/nginx/error.log
  ```
- Install logrotate rule at `/etc/logrotate.d/snapforge`:
  ```text
  /var/log/snapforge/*.log {
      daily
      missingok
      rotate 14
      compress
      delaycompress
      notifempty
      copytruncate
  }
  ```
- Monitor disk usage (`df -h /opt/snapforge`) — SnapForge guards writes cleanly via `MIN_FREE_STORAGE_MB` and returns HTTP `507` before filling root disks.

---

## 24. Updating the Application

```bash
# 1. Take pre-update backup
sudo /opt/snapforge/deploy/scripts/backup.sh /var/backups/snapforge

# 2. Pull updated release
cd /opt/snapforge
sudo -u snapforge git fetch origin && sudo -u snapforge git checkout main && sudo -u snapforge git pull origin main

# 3. Dependencies, migrations, static assets
sudo -u snapforge /opt/snapforge/venv/bin/pip install -r requirements.txt
sudo -u snapforge /opt/snapforge/venv/bin/python manage.py migrate --noinput
sudo -u snapforge /opt/snapforge/venv/bin/python manage.py collectstatic --noinput
sudo -u snapforge /opt/snapforge/venv/bin/python manage.py check --deploy

# 4. Restart cleanly & smoke test
sudo systemctl restart snapforge
curl -fsS https://OWNER_SUPPLIED_DOMAIN/health/
```

---

## 25. Rollback Procedure

```bash
cd /opt/snapforge
sudo -u snapforge git log -n 5 --oneline
sudo -u snapforge git checkout <PREVIOUS_WORKING_COMMIT_OR_TAG>
sudo -u snapforge /opt/snapforge/venv/bin/pip install -r requirements.txt
sudo -u snapforge /opt/snapforge/venv/bin/python manage.py collectstatic --noinput
# If schema rollback is required, restore pre-update database backup:
# sudo /opt/snapforge/deploy/scripts/restore.sh /var/backups/snapforge/<STAMP>
sudo systemctl restart snapforge
curl -fsS https://OWNER_SUPPLIED_DOMAIN/health/
```

---

## 26. Troubleshooting

| Symptom | Root Cause & Fix |
|---|---|
| `Command check --deploy` fails with missing `DJANGO_SECRET_KEY` | Ensure `.env` exists at `/opt/snapforge/.env` with `DJANGO_SECRET_KEY` set and loadable by systemd `EnvironmentFile`. |
| Playwright capture fails with `Host system is missing dependencies` or library error | Re-run `sudo /opt/snapforge/venv/bin/playwright install-deps chromium` and `sudo -u snapforge /opt/snapforge/venv/bin/playwright install chromium`. |
| Desktop `Screen Capture` button shows unsupported message | Open the app over `https://OWNER_SUPPLIED_DOMAIN` (or `http://localhost:8000` locally) in Desktop Chrome or Edge; plain remote `http://` blocks `getDisplayMedia`. |
| Mode B Manual Scroll returns `404 session not found` in production | Confirm Gunicorn runs with `--workers 1 --worker-class gthread --threads 8` (never multiple independent Gunicorn worker processes without session affinity). |
| Large uploads fail with `413 Request Entity Too Large` | Verify Nginx `client_max_body_size 60M;` is active and matches `.env` `MAX_UPLOAD_MB=50`. |
| `502 Bad Gateway` on very tall URL captures | Ensure `proxy_read_timeout 300s;` in Nginx and `--timeout 300` in Gunicorn match `CAPTURE_MAX_DURATION_SEC`. |

---

## 27. Client Handover Checklist

Confirm every item before client sign-off:
- [ ] Domain DNS (`OWNER_SUPPLIED_DOMAIN`) resolves to `OWNER_SUPPLIED_PUBLIC_IP`
- [ ] HTTPS certificate issued and auto-renewal verified (`certbot.timer`)
- [ ] `.env` permissions locked (`600`), `DJANGO_DEBUG=False`, fresh `DJANGO_SECRET_KEY` active
- [ ] `python manage.py check --deploy` exits `0` cleanly
- [ ] `python manage.py verify_environment` confirms PostgreSQL + Media dir writable + Chromium launch
- [ ] `GET https://OWNER_SUPPLIED_DOMAIN/health/` returns `200 {"status": "healthy", "database": "ok"}`
- [ ] Admin superuser created; test user registration, capture, export (`PNG`, `PDF`, `ZIP`), and editor tested
- [ ] Nightly PostgreSQL + media backup cron scheduled and tested (`backup.sh` / `restore.sh`)
- [ ] Chrome Extension unpacked/Web Store build tested against `https://OWNER_SUPPLIED_DOMAIN`
