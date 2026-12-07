#!/bin/bash
# Запуск на Mac: MLX-сервер модели на хосте (:8090) + docker compose стек.
# Первый раз сначала выполните ./scripts/mac_setup.sh
set -e
cd "$(dirname "$0")/.."

MLX_VENV="${MLX_VENV:-.serena/claude_tmp/mlx-venv}"
OUT="${MLX_MODEL_DIR:-models/Qwen3-VL-8B-form13-mlx8}"
LOG=".serena/claude_tmp/mlx-server.log"

[ -f "$OUT/config.json" ] || { echo "Нет $OUT — запустите ./scripts/mac_setup.sh" >&2; exit 1; }

if curl -sf -m 2 http://127.0.0.1:8090/health >/dev/null; then
  echo "==> MLX-сервер уже запущен"
else
  mkdir -p "$(dirname "$LOG")"
  source "$MLX_VENV/bin/activate"
  nohup python -m mlx_vlm.server --model "$OUT" --host 127.0.0.1 --port 8090 --max-tokens 1500 > "$LOG" 2>&1 &
  echo "==> Запуск MLX-сервера (лог: $LOG)"
  for _ in $(seq 1 60); do curl -sf -m 2 http://127.0.0.1:8090/health >/dev/null && break; sleep 2; done
fi

docker compose -f docker-compose.yml -f docker-compose.mac.yml up -d db api nginx frontend
echo "==> UI: https://localhost"
