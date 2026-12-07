FROM python:3.12-slim
WORKDIR /app
# большие колёса (torch, CUDA) на медленном канале: больше времени и повторов
ENV PIP_DEFAULT_TIMEOUT=120 PIP_RETRIES=10
# Базовые утилиты
RUN apt-get update && apt-get install -y --no-install-recommends git && rm -rf /var/lib/apt/lists/*

# Предустановленное окружение для обучения (LoRA/QLoRA).
# torch + torchvision ставятся до LLaMA-Factory, чтобы не получить CPU-торч.
RUN pip install --no-cache-dir torch torchvision torchaudio --index-url https://download.pytorch.org/whl/cu124
# Фиксируем transformers 4.57.x: есть Qwen3-VL (>=4.55) и старые имена импортов (<5.0)
RUN pip install --no-cache-dir "transformers>=4.57.0,<5.0.0"
# LLaMA-Factory закреплён на конкретном commit, чтобы сборка была повторяемой.
ARG LLAMA_FACTORY_REF=dced5f8804bfbf7109ef7c14401db6bd5cce7e53
RUN git clone https://github.com/hiyouga/LLaMA-Factory.git /opt/LLaMA-Factory \
    && cd /opt/LLaMA-Factory \
    && git checkout "$LLAMA_FACTORY_REF" \
    && pip install --no-cache-dir -e /opt/LLaMA-Factory
# LLF может подтянуть transformers 5.x; откатываем до 4.57 —
# там и Qwen3-VL есть, и is_jieba_available ещё не переименован.
RUN pip install --no-cache-dir "transformers>=4.57.0,<5.0.0" --force-reinstall --no-deps

# Зависимости API ставим последними: закреплённые версии (pillow, fastapi/starlette и др.) должны победить
# более старые ограничения LLaMA-Factory/gradio. Веб-интерфейс gradio в API не используется,
# pip напишет о конфликте версий — это ожидаемо.
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
    && pip install --no-cache-dir --upgrade "setuptools>=78.1.1" "wheel>=0.46.2"

COPY . .

# docker CLI (static) — чтобы контейнер мог останавливать/запускать vLLM
# + шрифт с кириллицей для PDF-экспорта (после COPY, чтобы не сбивать кэш torch выше)
RUN apt-get update && apt-get install -y --no-install-recommends curl fonts-dejavu-core && rm -rf /var/lib/apt/lists/* \
    && curl -fsSL https://download.docker.com/linux/static/stable/x86_64/docker-29.8.2.tgz -o /tmp/docker.tgz \
    && tar xzf /tmp/docker.tgz -C /tmp \
    && mv /tmp/docker/docker /usr/local/bin/docker \
    && rm -rf /tmp/docker.tgz /tmp/docker

# Контейнер работает не от root. Каталоги данных монтируются с хоста и должны принадлежать uid 10001
# (scripts/prepare_dirs.sh). HOME и кэши — в домашнем каталоге пользователя, чтобы обучение могло писать.
RUN groupadd -g 10001 app && useradd -u 10001 -g app -m -d /home/app app \
    && mkdir -p /app/static/acts /app/config /app/labels /app/dataset /app/models /home/app/.cache \
    && chown -R app:app /app /home/app
ENV HOME=/home/app XDG_CACHE_HOME=/home/app/.cache HF_HOME=/home/app/.cache/huggingface \
    MPLCONFIGDIR=/home/app/.cache/matplotlib TRITON_CACHE_DIR=/home/app/.cache/triton
USER app
EXPOSE 8000
# запрос приходит от nginx внутри сети: берём настоящий адрес клиента из X-Forwarded-For
CMD ["uvicorn", "server:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips", "*"]
