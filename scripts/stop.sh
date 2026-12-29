#!/bin/bash
#   ./scripts/stop.sh [--gpu]  # остановить контейнеры, данные остаются
#   ./scripts/stop.sh --down [--gpu]  # дополнительно удалить контейнеры
#   ./scripts/stop.sh --volumes [--gpu]  # удалить также тома PostgreSQL
set -e

cd "$(dirname "$0")/.."

DOWN="stop"
VOLUMES=()
LEGACY=0
for arg in "$@"; do
  case "$arg" in
    --down) DOWN="down" ;;
    --volumes) DOWN="down"; VOLUMES=(-v) ;;
    --gpu) LEGACY=1 ;;
    --no-gpu) LEGACY=0 ;;
    *) echo "Unknown option: $arg" >&2; exit 64 ;;
  esac
done

COMPOSE=(docker compose)
if [ "$LEGACY" -eq 1 ]; then
  COMPOSE=(docker compose -f docker-compose.yml -f docker-compose.legacy-gpu.yml --profile legacy-gpu)
fi

echo "==> Stopping services"
"${COMPOSE[@]}" "$DOWN" "${VOLUMES[@]}"

echo "==> Done."
