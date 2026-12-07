#!/bin/bash
set -e

MODEL_PATH="${MODEL_PATH:-/model}"
PORT="${PORT:-8000}"
ADAPTER_DIR="${ADAPTER_DIR:-/adapters}"
CONFIG_PATH="${CONFIG_PATH:-/config/config.yaml}"
LORA_ADAPTER="${LORA_ADAPTER:-}"

# Параметры нагрузки. Значения по умолчанию совпадают с прежними жёсткими; для боевого GPU их выбирают
# нагрузочным тестом (scripts/load_test.py): больше одновременных запросов и FP8 вместо bf16.
MAX_NUM_SEQS="${VLLM_MAX_NUM_SEQS:-1}"
MAX_MODEL_LEN="${VLLM_MAX_MODEL_LEN:-10240}"
MAX_BATCHED_TOKENS="${VLLM_MAX_NUM_BATCHED_TOKENS:-8192}"
GPU_MEMORY_UTILIZATION="${VLLM_GPU_MEMORY_UTILIZATION:-0.90}"
QUANTIZATION="${VLLM_QUANTIZATION:-}"
EXTRA_ARGS="${VLLM_EXTRA_ARGS:-}"
for name in MAX_NUM_SEQS MAX_MODEL_LEN MAX_BATCHED_TOKENS; do
    if ! [[ "${!name}" =~ ^[0-9]+$ ]]; then
        echo "ERROR: VLLM_$name must be a number, got: ${!name}" >&2
        exit 67
    fi
done
if ! [[ "$GPU_MEMORY_UTILIZATION" =~ ^0?\.[0-9]+$ ]]; then
    echo "ERROR: VLLM_GPU_MEMORY_UTILIZATION must be a fraction like 0.90, got: $GPU_MEMORY_UTILIZATION" >&2
    exit 67
fi
QUANTIZATION_ARGS=""
if [ -n "$QUANTIZATION" ]; then
    QUANTIZATION_ARGS="--quantization $QUANTIZATION"
fi

if [ ! -d "$MODEL_PATH" ] || [ ! -f "$MODEL_PATH/config.json" ]; then
    echo "ERROR: model is not found or incomplete: $MODEL_PATH" >&2
    echo "Expected model directory with config.json mounted to MODEL_PATH (default: /model)." >&2
    exit 64
fi

MODEL_WEIGHTS=$(find "$MODEL_PATH" -maxdepth 2 \( -name "*.safetensors" -o -name "pytorch_model*.bin" -o -name "*.bin" \) -print -quit 2>/dev/null || true)
if [ -z "$MODEL_WEIGHTS" ]; then
    echo "ERROR: model weights are not found in $MODEL_PATH" >&2
    echo "Expected .safetensors or .bin weight files near config.json." >&2
    exit 65
fi

if [ -z "$LORA_ADAPTER" ] && [ -f "$CONFIG_PATH" ]; then
    LORA_ADAPTER=$(python3 - <<PY
import re
from pathlib import Path

path = Path("$CONFIG_PATH")
text = path.read_text(encoding="utf-8")
in_nn = False
for line in text.splitlines():
    if re.match(r"^neural_network:\s*$", line):
        in_nn = True
        continue
    if in_nn and re.match(r"^[^\s].*:\s*", line):
        break
    if in_nn:
        m = re.match(r"^\s+lora_adapter:\s*(.*)$", line)
        if m:
            value = m.group(1).strip().strip('"\'')
            print(value)
            break
PY
)
fi

ADAPTER_ARGS=""
if [ -n "$LORA_ADAPTER" ]; then
    if [[ "$LORA_ADAPTER" = /* ]]; then
        ADAPTER_PATH="$LORA_ADAPTER"
    else
        ADAPTER_PATH="$ADAPTER_DIR/$LORA_ADAPTER"
    fi
    if [ ! -d "$ADAPTER_PATH" ] || { [ ! -f "$ADAPTER_PATH/adapter_config.json" ] && [ ! -f "$ADAPTER_PATH/adapter_model.safetensors" ]; }; then
        echo "ERROR: selected LoRA adapter is not found or incomplete: $LORA_ADAPTER ($ADAPTER_PATH)" >&2
        echo "Set neural_network.lora_adapter in config.yaml to an existing adapter directory under $ADAPTER_DIR, or leave it empty." >&2
        exit 66
    fi
    ADAPTER_NAME=$(basename "$ADAPTER_PATH")
    ADAPTER_ARGS="--enable-lora --lora-modules $ADAPTER_NAME=$ADAPTER_PATH --max-lora-rank 64"
fi

ARGS="--model $MODEL_PATH --host 0.0.0.0 --port $PORT --served-model-name qwen3-vl $ADAPTER_ARGS --max-model-len $MAX_MODEL_LEN --gpu-memory-utilization $GPU_MEMORY_UTILIZATION --max-num-seqs $MAX_NUM_SEQS --max-num-batched-tokens $MAX_BATCHED_TOKENS --skip-mm-profiling $QUANTIZATION_ARGS $EXTRA_ARGS"

echo "Starting vLLM: python3 -m vllm.entrypoints.openai.api_server $ARGS"
exec python3 -m vllm.entrypoints.openai.api_server $ARGS
