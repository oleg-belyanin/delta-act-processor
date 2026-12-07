FROM node:22-alpine AS build
WORKDIR /app
COPY package*.json ./
RUN npm ci --no-audit --no-fund
COPY . .
RUN npm run build

FROM nginx:1.30-alpine
# подтягиваем исправления пакетов ОС, вышедшие после сборки базового образа
RUN apk upgrade --no-cache
RUN rm -f /etc/nginx/conf.d/default.conf
COPY nginx.conf /etc/nginx/nginx.conf
COPY --from=build /app/dist /usr/share/nginx/html
# контейнер работает от пользователя nginx (порт 8080 > 1024, pid и временные файлы в /tmp)
USER nginx
EXPOSE 8080
CMD ["nginx", "-g", "daemon off;"]
