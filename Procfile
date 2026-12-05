web: python manage.py migrate --noinput && gunicorn config.wsgi:application --bind 0.0.0.0:${PORT:-8000} --worker-class gthread --workers 1 --threads 8 --timeout 300 --graceful-timeout 30
worker: celery -A config worker --loglevel=info
