#!/bin/bash
# Полный перезапуск сервисов. По умолчанию — целевой CPU-only runtime.
#   ./scripts/restart.sh [--build] [--no-gpu]
#   ./scripts/restart.sh --gpu [--build]  # прежний GPU-стенд
set -e

cd "$(dirname "$0")/.."

BUILD=()
LEGACY=0
for arg in "$@"; do
  case "$arg" in
    --build) BUILD=(--build) ;;
    --gpu) LEGACY=1 ;;
    --no-gpu) LEGACY=0 ;;
    *) echo "Unknown option: $arg" >&2; exit 64 ;;
  esac
done

COMPOSE=(docker compose)
START_ARGS=()
if [ "$LEGACY" -eq 1 ]; then
  COMPOSE=(docker compose -f docker-compose.yml -f docker-compose.legacy-gpu.yml --profile legacy-gpu)
  START_ARGS=(--gpu)
fi
if [ "${#BUILD[@]}" -gt 0 ]; then
  START_ARGS+=(--build)
fi

echo "==> Stopping services"
"${COMPOSE[@]}" down

echo "==> Starting services"
./scripts/start.sh "${START_ARGS[@]}"
