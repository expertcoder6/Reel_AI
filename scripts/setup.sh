#!/usr/bin/env sh
set -eu
cd "$(dirname "$0")/.."
command -v docker >/dev/null || { echo "Docker is required."; exit 1; }
docker compose version >/dev/null || { echo "Docker Compose v2 is required."; exit 1; }
[ -f .env ] || { cp .env.example .env; echo "Created .env (mock mode)."; }
echo "Next: docker compose up --build"
