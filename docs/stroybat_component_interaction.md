# Схема взаимодействия компонентов — Стройбат

Архитектура взаимодействия компонентов для интеграции со Стройбатом. Источник: [architecture.md](architecture.md), раздел 4. Схема сверена с действующей конфигурацией проекта `LLMServer`.

LLM-шлюз `llmgate.delta.local` уже развёрнут. GPU-нода и LoRA `qwen3.8-ocr` показаны как целевые компоненты.

```mermaid
%%{init: {"flowchart": {"nodeSpacing": 45, "rankSpacing": 70, "curve": "linear", "useMaxWidth": true}}}%%
flowchart LR
    subgraph clients["Интеграция со Стройбатом"]
        direction TB
        SB["Стройбат"]
        OCR["Сервис OCR<br/>ocr.delta.local · 10.77.95.68<br/>8 vCPU · 32 ГБ RAM"]
    end

    subgraph gateway["LLM-шлюз (развёрнут)<br/>llmgate.delta.local · 10.77.95.88<br/>4 vCPU · 8 ГБ RAM · SSD 50 ГБ"]
        direction TB
        GWN["nginx 1.30<br/>HTTPS :443 · :8443 · :9443"]
        LLM["LiteLLM 1.108.3 · :4000<br/>2 workers · ключи · лимиты<br/>least-busy · health checks · журнал"]
        PG[("PostgreSQL 16<br/>БД litellm")]
        REDIS[("Redis 7.4<br/>состояние роутера")]
        GWN -- "HTTP :4000" --> LLM
    end

    subgraph llmhost["Целевой LLM-сервер · llm.delta.local<br/>RTX PRO 6000 96 ГБ · 24 CPU · 128 ГБ RAM"]
        direction TB
        V["vLLM 0.33.0 · :8000"]
        BASE["Qwen3.8-27B FP8<br/>базовая модель"]
        L1["LoRA qwen3.8-ocr<br/>целевой адаптер"]
        V --- BASE
        BASE --- L1
    end

    SB -- "заявка + фото" --> OCR
    OCR -- "HTTPS :8443/v1<br/>ключ OCR" --> GWN
    LLM -- "HTTP :8000<br/>VLLM_API_KEY" --> V
    LLM -- "SQL :5432" --> PG
    LLM -- "TCP :6379" --> REDIS
    PG ~~~ V
    REDIS ~~~ V
```
