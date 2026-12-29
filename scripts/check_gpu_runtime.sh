#!/bin/bash
set -euo pipefail

if [ -f .env ]; then
    set -a
    # shellcheck disable=SC1091
    . ./.env
    set +a
fi

echo "== GPU =="
nvidia-smi

echo "== Docker GPU =="
docker run --rm --gpus all nvidia/cuda:12.4.1-base-ubuntu22.04 nvidia-smi >/dev/null

MODEL_DIR="${MODEL_HOST_DIR:-./models/Qwen3-VL-8B-Instruct}"
echo "== Model: $MODEL_DIR =="
test -d "$MODEL_DIR" || { echo "Model directory not found: $MODEL_DIR" >&2; exit 64; }
test -f "$MODEL_DIR/config.json" || { echo "config.json not found in $MODEL_DIR" >&2; exit 65; }
find "$MODEL_DIR" -maxdepth 2 \( -name "*.safetensors" -o -name "*.bin" \) -print -quit | grep -q . || { echo "Model weights not found in $MODEL_DIR" >&2; exit 66; }

echo "== Compose config =="
docker compose -f docker-compose.yml -f docker-compose.legacy-gpu.yml --profile legacy-gpu config >/dev/null

echo "== Build =="
docker compose -f docker-compose.yml -f docker-compose.legacy-gpu.yml --profile legacy-gpu build api frontend vllm

echo "== Start =="
docker compose -f docker-compose.yml -f docker-compose.legacy-gpu.yml --profile legacy-gpu up -d db vllm api frontend nginx

echo "== Containers =="
docker compose ps

echo "== API health =="
for i in {1..30}; do
    if curl -k -fsS https://localhost/health; then
        echo
        break
    fi
    sleep 5
done

echo "== vLLM models =="
curl -fsS http://localhost:8001/v1/models >/dev/null

echo "GPU runtime check passed"
