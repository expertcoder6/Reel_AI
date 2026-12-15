#!/usr/bin/env sh
set -eu
curl -fsS "${API_URL:-http://localhost:8000}/health/ready"; echo
curl -fsS -o /dev/null "${WEB_URL:-http://localhost:3000}/" && echo "frontend ok"
