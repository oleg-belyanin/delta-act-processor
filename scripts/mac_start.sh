#!/bin/bash
# Запуск на Mac без GPU: контейнеры приложения используют платформенный LLM-шлюз.
set -e
cd "$(dirname "$0")/.."

docker compose -f docker-compose.yml -f docker-compose.mac.yml up -d db api nginx frontend
echo "==> UI: https://localhost"
