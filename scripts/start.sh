#!/bin/bash
# Запуск сервисов act_processor.
#   ./scripts/start.sh           # целевой CPU-only runtime через LLM-шлюз
#   ./scripts/start.sh --build   # пересобрать образы перед запуском
#   ./scripts/start.sh --gpu     # прежний Qwen3-VL-стенд с профилем legacy-gpu
set -e

cd "$(dirname "$0")/.."

if [ ! -f .env ]; then
  echo "==> .env not found, creating from .env.example"
  if [ -f .env.example ]; then
    cp .env.example .env
  else
    touch .env
  fi
  if command -v python3 >/dev/null 2>&1; then
    secrets_tmp="$(mktemp)"
    python3 scripts/generate_secrets.py > "$secrets_tmp"
    while IFS='=' read -r key value; do
      [ -n "$key" ] || continue
      if grep -q "^${key}=" .env; then
        sed -i "s|^${key}=.*|${key}=${value}|" .env
      else
        printf '%s=%s\n' "$key" "$value" >> .env
      fi
    done < "$secrets_tmp"
    rm -f "$secrets_tmp"
  else
    echo "==> python3 not found; secrets were not generated automatically"
  fi
fi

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
SERVICES=(db api frontend nginx)
if [ "$LEGACY" -eq 1 ]; then
  COMPOSE=(docker compose -f docker-compose.yml -f docker-compose.legacy-gpu.yml --profile legacy-gpu)
  SERVICES+=(vllm)
fi

echo "==> Bringing up services: ${SERVICES[*]}"
"${COMPOSE[@]}" up -d "${BUILD[@]}" "${SERVICES[@]}"

echo "==> Waiting for services to become healthy..."
wait_health() {
  local name="$1"
  local url="$2"
  local i=0
  while [ "$i" -lt 30 ]; do
    if curl -sk -o /dev/null -w "%{http_code}" "$url" | grep -q 200; then
      echo "    $name: OK"
      return 0
    fi
    sleep 2
    i=$((i+1))
  done
  echo "    $name: NOT READY (check '${COMPOSE[*]} logs $name')"
  return 1
}

wait_health api https://127.0.0.1/health
if [ "$LEGACY" -eq 1 ]; then
  wait_health vllm http://127.0.0.1:8001/health
fi

echo "==> Done. Demo page: https://localhost/stub-stroybat.html"
