#!/bin/sh
set -e
mkdir -p "${DATA_DIR:-/data}"
python manage.py migrate --noinput
python manage.py collectstatic --noinput --verbosity 0
if [ -n "$DJANGO_SUPERUSER_PASSWORD" ] && [ -n "$DJANGO_SUPERUSER_USERNAME" ]; then
  python manage.py createsuperuser --noinput >/dev/null 2>&1 || true
fi
exec gunicorn config.wsgi -b 0.0.0.0:8000 -w 2 --access-logfile - --forwarded-allow-ips="*"
