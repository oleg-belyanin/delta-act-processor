# Карта документов проекта

Актуализировано 30.12.2026. Начните с [../ONBOARDING.md](../ONBOARDING.md) — он задаёт, какие документы считать актуальными, а какие историческими.

## Входные точки (корень проекта)

| Документ | Назначение |
| --- | --- |
| [../README.md](../README.md) | Первое знакомство, быстрый старт, структура папок |
| [../ONBOARDING.md](../ONBOARDING.md) | Главная навигация: назначение, карта кода, потоки данных, куда идти с задачей |
| [../INSTALLATION.md](../INSTALLATION.md), [../HTTPS_SETUP.md](../HTTPS_SETUP.md) | Установка и HTTPS |

## Работа агентов и план реализации

| Документ | Назначение |
| --- | --- |
| [../AGENTS.md](../AGENTS.md) | Обязательные правила работы агентов, границы изменений, данные и Git |
| [admin-first-start.md](admin-first-start.md) | Самодостаточная инструкция для Windows VDI и Git Bash. Обследование 0–0.8 без изменений, перенос GitHub Release через CLI или браузер, пилот на Docker 26, проверка HTTP и HTTPS по имени или IP, установка корня LiteLLM на шаге 5.А и проверка API |
| [implementation-plan.md](implementation-plan.md) | Основной план реализации и ввода сервиса OCR по карточкам |
| [plan-process.md](plan-process.md) | Формат плана и карточек, статусы, зависимости, время, расщепление и evidence |
| [plan-testing.md](plan-testing.md) | Контуры и обязательные проверки по типу изменения |
| [evidence/README.md](evidence/README.md) | Правила и шаблон подтверждений фактических прогонов |

## Бизнес-документы (docs/)

| Документ | Назначение |
| --- | --- |
| [Требования MVP — сверка актов.docx](ft/Требования%20MVP%20—%20сверка%20актов.docx) | Требования к MVP по итогам встречи 08.10.2026: критичные поля, сценарий, пилот |
| [План доработки Октябрь.docx](ft/План%20доработки%20Октябрь.docx) | План внедрения сверки V2-guard: этапы 1–5, вопросы к Стройбату, критерии включения |

## Эксплуатация и интеграция приложения (docs/)

| Документ | Для кого |
| --- | --- |
| [technical_manual.md](technical_manual.md) | IT: установка, запуск, обновление, бэкап, логи, обучение |
| [release.md](release.md) | IT: повторяемый AMD64-выпуск, SBOM/Trivy, проверка и офлайн-установка |
| [lifecycle.md](lifecycle.md) | IT: постоянное хранилище, повторная установка, обновление, backup и совместимый откат |
| [backup_restore.md](backup_restore.md) | IT: ежедневные проверенные копии, восстановление, ротация и сроки хранения |
| [infrastructure_request.md](infrastructure_request.md) | IT/ИБ: запрос ВМ, DNS/TLS, сети, реестров, ключа OCR и резервного хранилища |
| [project_overview.md](project_overview.md) | Все: описание проекта и папок |
| [beginner_manual.md](beginner_manual.md) | Операторы без технических знаний |
| [security_overview.md](security_overview.md) | ИБ: компоненты, порты, потоки данных, ПДн, секреты, остаточные риски |
| [pre_audit_checklist.md](pre_audit_checklist.md) | IT: что проверить перед аудитом и деплоем |
| [disaster_recovery.md](disaster_recovery.md) | IT: восстановление после сбоя |
| [gpu_server_check.md](gpu_server_check.md) | IT: проверка прежнего GPU-стенда `legacy-gpu` |
| [model_switching.md](archive/model_switching.md) | ⚠️ В архиве: действует только для текущего стенда Qwen3-VL |
| ~~mac_setup.md~~ | ⚠️ В архиве: dev-режим на малой модели выведен, см. [architecture.md](architecture.md) §6.3 |
| [known_issues.md](known_issues.md) | Все: известные ограничения и риски |
| [hint_verification.md](hint_verification.md) | Разработка: сверка акта с данными заявки (подсказки), результаты исследования |
| [stroybat_api_contract.md](stroybat_api_contract.md) | Прежний синхронный API `/process-act`: одно фото лицевой стороны |
| [stroybat_api_contract_v2.md](stroybat_api_contract_v2.md) | ⭐ Целевой API `/v2`: независимые фотографии, очередь, опрос, замена, сверка, отчётность и webhook |
| [stroybat_api_v2.openapi.yaml](stroybat_api_v2.openapi.yaml) | Машиночитаемая спецификация OpenAPI 3.1; целевые endpoint просмотра `/v2/docs` и `/v2/openapi.json` |
| [api_contract_changes.md](api_contract_changes.md) | История проектных решений, различия `/v1` и `/v2`, фактический baseline и ссылки на нормативный контракт |
| `stroybat_api_methods_review.docx` | Разбор методов API Стройбата (05.10) |

## Архитектура

| Документ | Назначение |
| --- | --- |
| [architecture.md](architecture.md) | ⭐ Текущая и целевая архитектура приложения (mermaid), пробелы и меры, версии зависимостей, сайзинг железа |
| [stroybat_component_interaction.md](stroybat_component_interaction.md) | Целевая схема Стройбат/OCR: внутренние и внешние модели через LiteLLM и Check Point Security Gateway |
| [architecture_changes_2026-12-07.md](architecture_changes_2026-12-07.md) | Изменения `2bfdc2e → 2cb3689`, последствия и новые предложения по архитектуре/API |
| `LLM_platform_infrastructure_v1.11.docx` | Архитектура общей LLM-платформы: размещение компонентов, ресурсы, расчёт VRAM и нагрузки |
| `LLM_platform_infrastructure_scheme_v2.drawio` / `.svg` | Текущая схема размещения и разрешённых соединений |
| [archive/platform/](archive/platform) | Версии 1.0–1.10 и старая схема (v1) — только для истории |

## Данные и обучение (stage1_demo/)

| Документ | Назначение |
| --- | --- |
| [FORM_SCHEMAS.md](../stage1_demo/FORM_SCHEMAS.md) | Поля форм (Форма-15 текущая, Форма-13 историческая) |
| [LABELING_GUIDE.md](../stage1_demo/LABELING_GUIDE.md) | Правила разметки |
| [SERVER_TRAINING_PREP.md](../stage1_demo/SERVER_TRAINING_PREP.md) | Подготовка к обучению на арендованном GPU-сервере |
| [README.md](../stage1_demo/README.md) | Обзор папки данных |
| `prompts/`, `results/`, `eval/` | Промпты по формам; отчёты прогонов и проверок |

Контроль качества разметки: [../Проверка_эталонов_Форма-15/Сверка_с_Yandex_OCR.md](../Проверка_эталонов_Форма-15/Сверка_с_Yandex_OCR.md).

## Отчёты и результаты (reports/)

| Документ | Назначение |
| --- | --- |
| [accuracy_report_mac.md](../reports/accuracy_report_mac.md) | Точность распознавания Формы-13 (Mac, MLX), 24.09 |
| [testing_results.md](../reports/testing_results.md) | Сравнение моделей и конвейеров: базовые 32B/35B vs дообученная 8B, Yandex/Paddle рукопись, 24–25.09 |
| [openrouter_benchmark.md](../reports/openrouter_benchmark.md) | Замеры внешних моделей через OpenRouter |
| `security/` | Артефакты ИБ: pip-freeze, отчёты Trivy |
| `act_processor/` | ⚠️ **Замороженный снапшот всего проекта на 16.10.2026** (аудит). Не использовать как актуальные документы — живые копии лежат в своих местах |

## Архив (docs/archive/)

Устаревшие документы, сохранённые для истории (см. [archive/README.md](archive/README.md)): старые планы этапов, STATUS/STAGES/TRAINING_STEPS, HANDOFF, инструкции по старой модели (mac_setup, model_switching), версии 1.0–1.10 платформенной архитектуры.
