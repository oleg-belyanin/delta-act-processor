FROM nginx:1.30-alpine

# исправления пакетов ОС, вышедшие после сборки базового образа; openssl нужен для самоподписанного сертификата
RUN apk upgrade --no-cache && apk add --no-cache openssl \
    && rm -f /docker-entrypoint.d/10-listen-on-ipv6-by-default.sh /etc/nginx/conf.d/default.conf

COPY nginx.conf /etc/nginx/nginx.conf
COPY http-api.conf /etc/nginx/act-http/api.conf
COPY 10-certs.sh /docker-entrypoint.d/10-certs.sh

# каталоги, в которые пишет пользователь nginx (порты 8080/8443 > 1024, pid и временные файлы в /tmp)
RUN sed -i 's/\r$//' /docker-entrypoint.d/10-certs.sh && chmod +x /docker-entrypoint.d/10-certs.sh \
    && mkdir -p /etc/nginx/certs-auto /etc/nginx/certs-active /etc/nginx/certs-enterprise /var/cache/nginx \
    && chown -R nginx:nginx /etc/nginx/certs-auto /etc/nginx/certs-active /var/cache/nginx

USER nginx
EXPOSE 8080 8443 18080
