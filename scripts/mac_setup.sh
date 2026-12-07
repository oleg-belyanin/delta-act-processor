#!/bin/bash
# Разовая подготовка запуска на Mac (Apple Silicon): ставит mlx-vlm и конвертирует
# обученную merged-модель models/Qwen3-VL-8B-form13 в 8-бит MLX (~9 ГБ, нужно ~10 ГБ на диске).
# Оригинальная модель не изменяется.
set -e
cd "$(dirname "$0")/.."

MLX_VENV="${MLX_VENV:-.serena/claude_tmp/mlx-venv}"
SRC_MODEL="models/Qwen3-VL-8B-form13"
BASE_MODEL="models/Qwen3-VL-8B-Instruct"
STAGE="${MLX_STAGE:-.serena/claude_tmp/form13-src}"
OUT="${MLX_MODEL_DIR:-models/Qwen3-VL-8B-form13-mlx8}"

command -v uv >/dev/null || { echo "Нужен uv: brew install uv" >&2; exit 1; }
[ -f "$SRC_MODEL/config.json" ] || { echo "Нет $SRC_MODEL" >&2; exit 1; }
[ -f "$BASE_MODEL/config.json" ] || { echo "Нет $BASE_MODEL (нужен его config.json)" >&2; exit 1; }

[ -d "$MLX_VENV" ] || uv venv "$MLX_VENV" --python 3.12
source "$MLX_VENV/bin/activate"
uv pip install -q mlx-vlm

if [ -f "$OUT/config.json" ]; then
  echo "==> $OUT уже существует, конвертация пропущена"
  exit 0
fi

# Модель обучена/сохранена transformers 5.x (rope_parameters), mlx-vlm ждёт формат 4.x.
# Веса те же (ключи совпадают с базовой), поэтому берём config.json базовой модели.
rm -rf "$STAGE" && mkdir -p "$STAGE"
for f in "$SRC_MODEL"/*; do ln -s "$PWD/$f" "$STAGE/"; done
rm "$STAGE/config.json"
cp "$BASE_MODEL/config.json" "$STAGE/config.json"

python -m mlx_vlm convert --hf-path "$STAGE" --mlx-path "$OUT" -q --q-bits 8
echo "==> Готово: $OUT"
