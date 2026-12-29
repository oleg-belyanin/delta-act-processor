# Tech stack

- Backend: Python 3.12 (Docker `python:3.12-slim`), FastAPI 0.115, uvicorn, asyncpg (PostgreSQL 18.6), pydantic, python-jose JWT, passlib/bcrypt, Pillow, openpyxl/reportlab (экспорт, PDF со шрифтом DejaVu), pytest. Pins: `docker/api/requirements.txt`
- Основной образ api — CPU-only. Прежнее обучение (только `Dockerfile.legacy-gpu`): torch cu124, transformers `>=4.57,<5`, LLaMA-Factory на закреплённом commit.
- Основной инференс: Qwen3.8-27B через LLM-шлюз, маршрут `qwen3.8-ocr`. Прежняя Qwen3-VL-8B-Instruct + LoRA доступна только в профиле `legacy-gpu`; Ollama/MLX из поддерживаемого dev-запуска выведены.
- Frontend: React 18, Vite 5, Tailwind 3, react-router-dom 6, chart.js 4; npm (`package-lock.json`)
- Инфраструктура: docker compose (base + `dev`/`prod`/`mac`/`legacy-gpu` overrides), nginx 1.30
- Локально на Mac pytest запускался под Python 3.14 (есть pycache cpython-314)
