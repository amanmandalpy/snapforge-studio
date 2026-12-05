# Production Dockerfile for AWS (ECS / App Runner / EC2) and Google Cloud (Cloud Run / GKE)
FROM mcr.microsoft.com/playwright/python:v1.58.0-noble

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PORT=8000

WORKDIR /app

# Install Python dependencies
COPY requirements.txt .
RUN pip install --upgrade pip && pip install -r requirements.txt

# Copy project files
COPY . .

# Create runtime directories & build static assets cleanly
RUN mkdir -p /app/media /app/Screenshots /app/staticfiles \
    && DJANGO_DEBUG=True python manage.py collectstatic --noinput

# Run as non-root user for container security hardening
RUN groupadd -r snapforge && useradd -r -g snapforge -d /home/snapforge -m snapforge \
    && chown -R snapforge:snapforge /app /home/snapforge \
    && chmod -R o+rX /ms-playwright || true

ENV PLAYWRIGHT_BROWSERS_PATH=/ms-playwright
USER snapforge

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health/').read()" || exit 1

CMD ["sh", "-c", "python manage.py migrate --noinput && gunicorn config.wsgi:application --bind 0.0.0.0:${PORT:-8000} --worker-class gthread --workers ${GUNICORN_WORKERS:-1} --threads ${GUNICORN_THREADS:-8} --timeout 300 --graceful-timeout 30 --access-logfile - --error-logfile -"]
