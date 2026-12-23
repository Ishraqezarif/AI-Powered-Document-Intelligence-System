#!/bin/bash
# API + worker in ONE container, because a Render disk can be attached to only one service and both need the
# uploaded files. If either process exits, the container exits and Render restarts it.
set -e
mkdir -p /data/storage /data/models
chown -R app /data
exec runuser -u app -- bash -c '
  python manage.py migrate --noinput
  python manage.py seed_demo
  celery -A config worker -l info --concurrency "${WORKER_CONCURRENCY:-2}" -Q default &
  gunicorn config.wsgi:application -b 0.0.0.0:${PORT:-8000} --workers 2 --timeout 120 &
  wait -n
  exit 1
'
