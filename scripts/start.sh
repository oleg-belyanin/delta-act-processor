#!/bin/bash
# Запуск всех сервисов проекта act_processor_docs_emb.
# Использование:
#   ./scripts/start.sh           # поднять контейнеры (если образы уже собраны)
#   ./scripts/start.sh --build   # пересобрать образы api/frontend перед запуском
#   ./scripts/start.sh --gpu     # явно включить gpu-профиль для vllm (по умолчанию вкл)
set -e

# работаем из каталога проекта, откуда бы скрипт ни был запущен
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
  echo "==> .env created. Demo mode uses REQUIRE_API_KEY=false by default."
fi

BUILD=""
PROFILE_GPU=1
for arg in "$@"; do
  case "$arg" in
    --build) BUILD="--build" ;;
    --no-gpu) PROFILE_GPU=0 ;;
  esac
done

echo "==> Bringing up base services (db, api, frontend, nginx)"
docker compose up -d $BUILD db api frontend nginx

if [ "$PROFILE_GPU" -eq 1 ]; then
  echo "==> Bringing up vllm (gpu profile)"
  docker compose --profile gpu up -d $BUILD vllm
else
  echo "==> vllm skipped (--no-gpu)"
fi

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
  echo "    $name: NOT READY (check 'docker compose logs $name')"
  return 1
}

wait_health api     https://127.0.0.1/health
wait_health vllm   http://127.0.0.1:8001/health

echo "==> Done. Demo page: https://localhost/stub-stroybat.html"
