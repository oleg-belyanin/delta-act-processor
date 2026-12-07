# Tech stack

- Backend: Python 3.12 (Docker `python:3.12-slim`), FastAPI 0.115, uvicorn, asyncpg (PostgreSQL 18.6), pydantic, python-jose JWT, passlib/bcrypt, Pillow, openpyxl/reportlab (экспорт, PDF со шрифтом DejaVu), pytest. Pins: `docker/api/requirements.txt`
- Обучение (в образе api): torch cu124, transformers `>=4.57,<5` (важно: 5.x ломает LLaMA-Factory), LLaMA-Factory на закреплённом commit (`LLAMA_FACTORY_REF` в Dockerfile)
- Прежняя модель: Qwen3-VL-8B-Instruct + LoRA (форма-13); сервинг vLLM (profile `gpu`), в dev — Ollama `qwen3-vl:8b` на хосте. Дальнейшее обучение запланировано на другой модели, название пока не задано; история и условия передачи: `mem:model_history`
- Frontend: React 18, Vite 5, Tailwind 3, react-router-dom 6, chart.js 4; npm (`package-lock.json`)
- Инфраструктура: docker compose (base + `dev`/`prod`/`https` overrides), nginx 1.28
- Локально на Mac pytest запускался под Python 3.14 (есть pycache cpython-314)
