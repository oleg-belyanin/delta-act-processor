FROM python:3.12-slim
WORKDIR /app
ENV PIP_DEFAULT_TIMEOUT=120 PIP_RETRIES=10

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
    && pip install --no-cache-dir --upgrade "setuptools>=78.1.1" "wheel>=0.46.2"

COPY . .

# Шрифт с кириллицей для PDF-экспорта.
RUN apt-get update && apt-get install -y --no-install-recommends fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/*

# Контейнер работает не от root. Каталоги данных монтируются с хоста и должны принадлежать uid 10001
# (scripts/prepare_dirs.sh).
RUN groupadd -g 10001 app && useradd -u 10001 -g app -m -d /home/app app \
    && mkdir -p /app/static/acts /app/config /app/labels /app/dataset /home/app/.cache \
    && chown -R app:app /app /home/app
ENV HOME=/home/app XDG_CACHE_HOME=/home/app/.cache \
    MPLCONFIGDIR=/home/app/.cache/matplotlib
USER app
EXPOSE 8000
# запрос приходит от nginx внутри сети: берём настоящий адрес клиента из X-Forwarded-For
CMD ["uvicorn", "server:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips", "*"]
