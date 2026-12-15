#!/usr/bin/env sh
# Delete temporary working files older than 24 hours. Project media is never touched.
set -eu
cd "$(dirname "$0")/.."
docker compose exec -T celery_worker sh -c \
  'find /app/storage/temp -type f -mmin +1440 -not -path "*/models/*" -print -delete'
