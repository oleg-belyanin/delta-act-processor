# Тег образа задаётся VLLM_IMAGE в .env (docker-compose передаёт его как build arg)
ARG VLLM_IMAGE=vllm/vllm-openai:v0.11.0
FROM ${VLLM_IMAGE}

# Исправления пакетов ОС, вышедшие после сборки базового образа (в основном linux-libc-dev, openssl).
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get -y --no-install-recommends upgrade \
    && rm -rf /var/lib/apt/lists/*

# Библиотеки с известными уязвимостями, которые vLLM не ограничивает сверху; сам vllm, torch и fastapi не трогаем.
RUN pip install --no-cache-dir --upgrade "pillow>=13.0.0" urllib3 aiohttp cbor2 wheel

# Инструменты профилирования NVIDIA и их Java-библиотеки не нужны для работы сервера.
RUN rm -rf /opt/nvidia/nsight-compute /opt/nvidia/nsight-systems* \
    && find / -xdev -type f -name '*.jar' \( -name 'jackson-*' -o -name 'httpcore5*' \) -delete 2>/dev/null || true

ENV MODEL_PATH=/model
COPY entrypoint.sh /entrypoint.sh
# на случай CRLF-переносов из Windows-чекаута
RUN sed -i 's/\r$//' /entrypoint.sh && chmod +x /entrypoint.sh

# Работает не от root. Кэши vLLM, torch и HF — в /cache (том vllm_cache в compose).
RUN groupadd -g 10001 vllm && useradd -u 10001 -g vllm -m -d /cache vllm \
    && mkdir -p /cache && chown -R vllm:vllm /cache
ENV HOME=/cache XDG_CACHE_HOME=/cache HF_HOME=/cache/huggingface VLLM_CACHE_ROOT=/cache/vllm \
    TRITON_CACHE_DIR=/cache/triton TORCHINDUCTOR_CACHE_DIR=/cache/torchinductor
USER 10001
EXPOSE 8000
ENTRYPOINT ["/entrypoint.sh"]
