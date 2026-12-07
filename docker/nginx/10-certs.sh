#!/bin/sh
# Выбор сертификата для HTTPS. Запускается стандартным entrypoint nginx до старта.
#   1. server.crt и server.key в /etc/nginx/certs-enterprise (каталог docker/nginx/certs) — сертификат предприятия;
#   2. иначе самоподписанный, он создаётся один раз и хранится в томе /etc/nginx/certs-auto.
set -eu

ENTERPRISE=/etc/nginx/certs-enterprise
AUTO=/etc/nginx/certs-auto
ACTIVE=/etc/nginx/certs-active

mkdir -p "$ACTIVE"

if [ -s "$ENTERPRISE/server.crt" ] && [ -s "$ENTERPRISE/server.key" ]; then
    ln -sf "$ENTERPRISE/server.crt" "$ACTIVE/server.crt"
    ln -sf "$ENTERPRISE/server.key" "$ACTIVE/server.key"
    echo "10-certs: используется сертификат предприятия"
    exit 0
fi

NAME="${TLS_SERVER_NAME:-$(hostname)}"
if [ ! -s "$AUTO/server.crt" ] || [ ! -s "$AUTO/server.key" ]; then
    echo "10-certs: WARNING сертификата предприятия нет, создаётся самоподписанный для $NAME (825 дней)"
    openssl req -x509 -newkey rsa:3072 -nodes -days 825 \
        -keyout "$AUTO/server.key" -out "$AUTO/server.crt" \
        -subj "/CN=$NAME" \
        -addext "subjectAltName=DNS:$NAME,DNS:localhost,IP:127.0.0.1" >/dev/null 2>&1
    chmod 600 "$AUTO/server.key"
else
    echo "10-certs: WARNING используется ранее созданный самоподписанный сертификат"
fi
ln -sf "$AUTO/server.crt" "$ACTIVE/server.crt"
ln -sf "$AUTO/server.key" "$ACTIVE/server.key"
