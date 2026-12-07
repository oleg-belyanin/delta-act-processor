#!/bin/bash
# Полный перезапуск всех сервисов проекта act_processor_docs_emb.
# Останавливает и удаляет контейнеры, затем поднимает заново.
# Использование:
#   ./scripts/restart.sh           # перезапуск на существующих образах
#   ./scripts/restart.sh --build   # пересобрать образы api/frontend перед запуском
#   ./scripts/restart.sh --no-gpu  # не поднимать vllm (если нет GPU)
set -e

cd "$(dirname "$0")/.."

BUILD=""
PROFILE_GPU=1
for arg in "$@"; do
  case "$arg" in
    --build) BUILD="--build" ;;
    --no-gpu) PROFILE_GPU=0 ;;
  esac
done

echo "==> Stopping all services"
if [ "$PROFILE_GPU" -eq 1 ]; then
  docker compose --profile gpu down
else
  docker compose down
fi

echo "==> Starting services"
./scripts/start.sh $BUILD $( [ "$PROFILE_GPU" -eq 0 ] && echo "--no-gpu" )
