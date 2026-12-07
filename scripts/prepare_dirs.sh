#!/usr/bin/env bash
# Подготовка каталогов данных на Linux-сервере. Контейнеры api и vllm работают от uid 10001 (не root),
# поэтому каталоги, которые они пишут, должны ему принадлежать. Запускать из корня репозитория с sudo.
set -euo pipefail

UID_GID="${APP_UID_GID:-10001:10001}"
cd "$(dirname "$0")/.."

dirs=(static/acts config stage1_demo/labels stage1_demo/labels_back stage1_demo/dataset models)
for d in "${dirs[@]}"; do
    mkdir -p "$d"
    chown -R "$UID_GID" "$d"
    echo "OK  $d -> $UID_GID"
done
echo "Каталог docker/nginx/certs читается любым пользователем (контейнер nginx работает от nginx): положите туда server.crt и server.key."
