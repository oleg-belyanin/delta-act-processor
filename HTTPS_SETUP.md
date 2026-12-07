# HTTPS

HTTPS включён всегда. Снаружи открыты порты `443` (HTTPS) и `80` (отвечает `308` на HTTPS). Отдельного compose-файла не нужно.

## Сертификат предприятия

Положите файлы в `docker/nginx/certs/` и перезапустите nginx:

```text
docker/nginx/certs/server.crt
docker/nginx/certs/server.key
```

```bash
docker compose up -d --force-recreate nginx
```

Файлы не коммитятся (`.gitignore`). Сертификат должен содержать имя или IP, по которому к серверу обращаются Стройбат и операторы.

## Если сертификата нет

При первом запуске nginx создаёт самоподписанный сертификат на 825 дней и сохраняет его в томе `nginx_certs` (в логе будет `WARNING`). Имя для сертификата задаётся `TLS_SERVER_NAME` в `.env`; без него берётся hostname контейнера, плюс `localhost` и `127.0.0.1`.

Пересоздать самоподписанный сертификат: `docker compose rm -sf nginx && docker volume rm <проект>_nginx_certs && docker compose up -d nginx`.

Стройбату на время пилота нужно либо добавить этот сертификат (`server.crt` из тома) в доверенные, либо вызывать API с отключенной проверкой; для постоянной работы заменить сертификатом предприятия.

## Порты

Порты на хосте меняются в `.env`: `HTTP_PORT` (по умолчанию 80) и `HTTPS_PORT` (443). Внутри контейнера nginx слушает 8080 и 8443 (не работает от root). Перенаправление с HTTP ведёт на стандартный порт 443; при нестандартном `HTTPS_PORT` обращайтесь по `https://адрес:порт` напрямую.

## Проверка

```bash
curl -k https://localhost/health
curl -sI http://localhost/ | head -3      # 308 на https://
```

Скрипты `scripts/e2e_test.py`, `scripts/load_test.py`, `scripts/test_api.py` по умолчанию не проверяют сертификат; `ACT_VERIFY_TLS=1` включает проверку.
