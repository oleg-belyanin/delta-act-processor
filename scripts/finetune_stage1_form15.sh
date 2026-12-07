#!/bin/bash
# Короткое демонстрационное LoRA/QLoRA-обучение для "Форма-15. Заказ-наряд".
# Запускать на Linux GPU-сервере с NVIDIA CUDA.

set -e

MODEL_PATH="${MODEL_PATH:-./models/Qwen3-VL-8B}"
DATASET_DIR="${DATASET_DIR:-./stage1_demo/dataset}"
OUTPUT_DIR="${OUTPUT_DIR:-./adapters/acts_form15_order_front_v1}"
LLAMA_FACTORY_DIR="${LLAMA_FACTORY_DIR:-./LLaMA-Factory}"

LORA_RANK="${LORA_RANK:-32}"
LORA_ALPHA="${LORA_ALPHA:-64}"
LEARNING_RATE="${LEARNING_RATE:-5e-5}"
EPOCHS="${EPOCHS:-5}"
BATCH_SIZE="${BATCH_SIZE:-1}"
GRAD_ACCUM="${GRAD_ACCUM:-4}"

echo "=== Stage 1 Form-15 LoRA/QLoRA training ==="
echo "Model:      $MODEL_PATH"
echo "Dataset:    $DATASET_DIR"
echo "Output:     $OUTPUT_DIR"
echo "LoRA:       rank=$LORA_RANK alpha=$LORA_ALPHA"
echo "Training:   lr=$LEARNING_RATE epochs=$EPOCHS batch=$BATCH_SIZE grad_accum=$GRAD_ACCUM"

if [ ! -f "$DATASET_DIR/train.jsonl" ]; then
  echo "ERROR: $DATASET_DIR/train.jsonl not found"
  exit 1
fi

if [ ! -f "$DATASET_DIR/val.jsonl" ]; then
  echo "ERROR: $DATASET_DIR/val.jsonl not found"
  exit 1
fi

if [ ! -d "$LLAMA_FACTORY_DIR" ]; then
  echo "ERROR: LLaMA-Factory not found at $LLAMA_FACTORY_DIR. Install it in the image beforehand."
  exit 1
fi

python3 "$LLAMA_FACTORY_DIR/src/train.py" \
  --stage sft \
  --do_train \
  --model_name_or_path "$MODEL_PATH" \
  --template qwen2_vl \
  --dataset form15_order_front \
  --eval_dataset form15_order_front_val \
  --dataset_dir "$DATASET_DIR" \
  --output_dir "$OUTPUT_DIR" \
  --overwrite_output_dir \
  --finetuning_type lora \
  --lora_rank "$LORA_RANK" \
  --lora_alpha "$LORA_ALPHA" \
  --lora_target q_proj,v_proj,k_proj,o_proj \
  --learning_rate "$LEARNING_RATE" \
  --num_train_epochs "$EPOCHS" \
  --per_device_train_batch_size "$BATCH_SIZE" \
  --per_device_eval_batch_size 1 \
  --gradient_accumulation_steps "$GRAD_ACCUM" \
  --lr_scheduler_type cosine \
  --warmup_ratio 0.03 \
  --logging_steps 1 \
  --eval_strategy epoch \
  --save_strategy epoch \
  --save_total_limit 2 \
  --load_best_model_at_end \
  --metric_for_best_model eval_loss \
  --greater_is_better false \
  --report_to none \
  --plot_loss \
  --bf16 \
  --gradient_checkpointing

echo "=== Done ==="
echo "Adapter saved to: $OUTPUT_DIR"
