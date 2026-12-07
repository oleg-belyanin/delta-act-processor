#!/bin/bash
# Остановка всех сервисов проекта act_processor_docs_emb.
# Использование:
#   ./scripts/stop.sh         # остановить контейнеры (данные остаются)
#   ./scripts/stop.sh --down  # дополнительно удалить контейнеры (сети/тома не трогаются)
#   ./scripts/stop.sh --volumes  # !!! полностью удалить и том Postgres (данные БД)
set -e

cd "$(dirname "$0")/.."

DOWN="stop"
VOLUMES=""
for arg in "$@"; do
  case "$arg" in
    --down) DOWN="down" ;;
    --volumes) DOWN="down"; VOLUMES="-v" ;;
  esac
done

echo "==> Stopping services (vllm + db + api + frontend + nginx)"
docker compose --profile gpu $DOWN $VOLUMES

echo "==> Done."
