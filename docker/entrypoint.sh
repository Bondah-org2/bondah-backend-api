#!/bin/sh
# Container entrypoint: `web`, `worker`, `beat`, or any other command.
set -e

case "$1" in
  web)
    python manage.py migrate --noinput
    # 2 * CPUs + 1, capped at 3 so the workers fit in WEB_MEM_LIMIT (~120 MB each).
    workers=$((2 * $(nproc) + 1))
    [ "$workers" -gt 3 ] && workers=3
    exec gunicorn config.wsgi:application \
      --bind 0.0.0.0:8000 \
      --workers "${GUNICORN_WORKERS:-$workers}" \
      --max-requests 500 \
      --max-requests-jitter 50 \
      --access-logfile -
    ;;
  worker)
    # -B embeds beat to save a process; only safe because there is one worker.
    # A child is replaced after 100 tasks or once it passes ~200 MB.
    exec celery -A config worker -B --schedule=/tmp/celerybeat-schedule \
      --loglevel=info \
      --concurrency="${CELERY_CONCURRENCY:-1}" \
      --max-tasks-per-child=100 \
      --max-memory-per-child=200000
    ;;
  beat)
    exec celery -A config beat --loglevel=info --schedule=/tmp/celerybeat-schedule
    ;;
  *)
    exec "$@"
    ;;
esac
