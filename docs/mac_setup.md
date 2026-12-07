# Запуск на Mac (Apple Silicon)

Для тестов без NVIDIA GPU. Обученная модель `models/Qwen3-VL-8B-form13` запускается на хосте через MLX
(vLLM на Mac не работает), остальной стек — в Docker. Скорость: ~1–2 минуты на акт.

Требования: Apple Silicon, 24 ГБ RAM и больше, Docker Desktop, `uv` (`brew install uv`), ~10 ГБ свободного места.

## Первый раз

```bash
./scripts/mac_setup.sh   # ставит mlx-vlm, конвертирует модель в 8-бит MLX (~9 ГБ) в models/Qwen3-VL-8B-form13-mlx8
```

Исходная модель не изменяется. В скрипте `config.json` берётся у базовой модели (`models/Qwen3-VL-8B-Instruct`),
потому что merged-модель сохранена transformers 5.x, а mlx-vlm ждёт формат 4.x; ключи весов совпадают.

## Запуск

```bash
./scripts/mac_start.sh   # MLX-сервер на 127.0.0.1:8090 + docker compose (db, api, nginx, frontend)
```

UI: https://localhost (вход: `ADMIN_USERNAME` / `ADMIN_PASSWORD` из `.env`, при пустом пароле — случайный, см. `docker compose logs api`). Лог MLX-сервера: `.serena/claude_tmp/mlx-server.log`.

Остановка: `docker compose -f docker-compose.yml -f docker-compose.mac.yml down` и `pkill -f mlx_vlm.server`.

## Как устроено

- `docker-compose.mac.yml` — override: снимает GPU-резервацию, задаёт `CONFIG_PATH=config.mac.yaml`, промпт Формы-13.
- `config/config.mac.yaml` — адрес нейросети `host.docker.internal:8090` и имя модели. Значения из config имеют приоритет
  над переменными окружения (`VLLM_URL`/`VLLM_MODEL`), поэтому их нельзя переопределить только через compose.
