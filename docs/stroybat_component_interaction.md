# Схема взаимодействия компонентов — Стройбат

Архитектура взаимодействия компонентов для интеграции со Стройбатом. Источник: [architecture.md](architecture.md), раздел 4. Схема синхронизирована с `LLMServer/docs/ARCHITECTURE.md` §3.1–3.2.

LLM-шлюз `llmgate.delta.local` уже развёрнут. Первый запуск использует базовую `qwen3.8` без адаптера. Доступность GPU-ноды проверяется в 4.013. После реализации и допуска LoRA конечным маршрутом станет `qwen3.8-ocr` (5.003).

Все backend-соединения LiteLLM проходят через Check Point Security Gateway. Внутренний запрос OCR направляется к `llm.delta.local:8000` по stateful fast path без AI Agent Security и HTTPS Inspection. Внешние модели доступны только к согласованным FQDN через HTTPS Inspection и AI Agent Security; прочие назначения запрещаются. Отдельный AI-роутер между LiteLLM и Check Point не используется.

LiteLLM выбирает заранее настроенный `api_base`, проверяет ключ, права и лимиты. AI Guardrails / Guard API дополняет проверку входа, выхода и custom API, но не проксирует трафик и не заменяет Security Gateway. Workforce AI Security контролирует прямой доступ к внешним AI-сервисам на рабочих местах и не заменяет серверную защиту OCR.

Префикс `ext-` используется для понятного каталога и прав ключа, но не является security-классификатором. Fallback допускается только между совместимыми deployment; каждое новое назначение независимо проверяется Check Point. Ошибка обязательной внешней проверки означает fail-closed. Отказ AI-blade или Guard API не останавливает внутренний fast path при исправном Security Gateway; полный отказ Security Gateway закрывается HA-требованиями платформы.

Первый внешний срез ИИ-шлюза поддерживает только текст: передача фотографий акта внешним моделям блокируется до отдельной проверки modalities, согласования обработки данных и стендовой приёмки по карточке 5.009.

```mermaid
%%{init: {"flowchart": {"nodeSpacing": 45, "rankSpacing": 65, "curve": "linear", "useMaxWidth": true}}}%%
flowchart LR
    subgraph clients["Интеграция со Стройбатом"]
        direction TB
        SB["Стройбат API<br/>stroybat-api.delta.ru<br/>VIP 10.77.241.47<br/>delta ext 78.31.160.47<br/>curator 185.94.109.65"]
        OCR["Сервис OCR<br/>ocr.delta.local · 10.77.95.68<br/>8 vCPU · 32 ГБ RAM · SSD 500 ГБ"]
    end

    subgraph gateway["LLM-шлюз (развёрнут)<br/>llmgate.delta.local · 10.77.95.88<br/>4 vCPU · 8 ГБ RAM · SSD 50 ГБ"]
        direction TB
        GWN["nginx 1.30<br/>HTTPS :443 · :8443 · :9443"]
        LLM["LiteLLM 1.108.3 · :4000<br/>2 workers · ключи · лимиты<br/>least-busy · health checks · журнал"]
        PG[("PostgreSQL 16<br/>БД litellm")]
        REDIS[("Redis 7.4<br/>состояние роутера")]
        GWN -- "HTTP :4000" --> LLM
    end

    CP[["Check Point<br/>Security Gateway<br/>FIREWALL<br/>destination-политики"]]
    DENY_GPU["Запрещено<br/>OCR → llm.delta.local:8000<br/>локальный vLLM / docker-proxy"]

    subgraph llmhost["Целевой LLM-сервер · llm.delta.local<br/>RTX PRO 6000 96 ГБ · 24 CPU · 128 ГБ RAM"]
        direction TB
        V["vLLM 0.33.0 · :8000"]
        BASE["Qwen3.8-27B FP8<br/>qwen3.8 · первый запуск"]
        L1["LoRA qwen3.8-ocr<br/>целевой адаптер"]
        V --- BASE
        BASE --- L1
    end

    EXT["Внешние LLM API<br/>разрешённые внешние модели"]

    SB -- "заявка + фото" --> OCR
    OCR -- "HTTPS :8443/v1<br/>ключ OCR" --> GWN
    OCR -. "прямой маршрут запрещён" .- DENY_GPU
    LLM -- "все backend-соединения<br/>api_base выбран LiteLLM" --> CP
    CP -- "llm.delta.local:8000<br/>Allow без AI · VLLM_API_KEY" --> V
    CP -- "approved FQDN:443<br/>HTTPS Inspection + AI Agent Security" --> EXT
    LLM -- "SQL :5432" --> PG
    LLM -- "TCP :6379" --> REDIS
    style CP fill:#fde2df,stroke:#cc2f2f,stroke-width:4px,color:#9b2c2c
    style DENY_GPU fill:#fde2df,stroke:#cc2f2f,stroke-width:3px,color:#9b2c2c
    style EXT fill:#edf0f5,stroke:#7a8594,stroke-width:2px,color:#1a202c
```

Граница целевого OCR-узла: на `ocr.delta.local / 10.77.95.68` с 8 vCPU, 32 ГБ RAM и SSD 500 ГБ
работают только `nginx`, `frontend`, `api` и `db` (PostgreSQL 18.6). Локальный vLLM, GPU,
`docker-socket-proxy` и Docker socket в runtime отсутствуют. Маршрут инференса один — HTTPS
`llmgate.delta.local:8443/v1` с отдельным ключом OCR; прямой `OCR → llm.delta.local:8000` запрещён.
Webhook к согласованному endpoint Стройбата является отдельным необязательным маршрутом уведомлений.

Офлайн-оценка выполняется отдельным прогоном на замороженном наборе, обучение — на отдельном GPU ≥80 ГБ.
Состав образов и томов, владельцы зависимостей и идентификаторы выпуска/модели/адаптера определены в
[architecture.md §4.1–4.5](architecture.md#41-целевой-ocr-узел-и-состав-runtime-образов).
