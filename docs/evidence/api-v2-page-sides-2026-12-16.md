# Постраничное OCR, стороны и объединение API v2 — 2026-12-16

- Карточка: 2.005.
- Взято в работу: 2026-12-16T13:23:49+03:00.
- Завершено: 2026-12-16T13:42:08+03:00.
- Время работы: 18m.
- Тип: закрывающий для контура `Локально`; сохранение стороны дополнительно проверено на одноразовом PostgreSQL в Docker.
- Код: `b73403df48518c0e8c81499ea2107969985b4919`, ветка `main`; рабочее дерево содержит изменения карточек 1.001–2.005 и предшествующие пользовательские документы/evidence.
- Среда: Ubuntu 22.04.5 LTS, x86_64; Python 3.12.7 (`.venv`), pytest 8.3.4, asyncpg 0.30.0; Docker 29.6.1, Compose 5.3.1.
- PostgreSQL: одноразовый контейнер `act-processor-2005-pg-20261216`, образ `postgres:18.6`, digest `sha256:e3d24f6906d0760bf4da0dae872415391ededefad23fd471c47dc53b0ddf3c42`; порт только на localhost `32770`.
- Нормативные источники: разделы 3 и 7 [контракта v2](../stroybat_api_contract_v2.md), [архитектура](../architecture.md), [методика](../plan-testing.md).

## 1. Реализованный результат

- Промпты [лицевой стороны](../../stage1_demo/prompts/form15_order_front_prompt.txt) и [оборота](../../stage1_demo/prompts/form15_acceptance_back_prompt.txt) требуют `document_heading`: `ЗАКАЗ-НАРЯД №` или `АКТ О ПРИЕМКЕ ВЫПОЛНЕННЫХ РАБОТ`. [ocr_service.py](../../docker/api/services/ocr_service.py) передаёт заголовок только в v2-интерфейс `recognize_page`; формат ответа прежнего v1 не изменился.
- [act_v2_service.py](../../docker/api/services/act_v2_service.py) определяет фактическую сторону по заголовку, сохраняет клиентский `side` отдельно от `detected_side`, формирует `side_mismatch`/`side_unknown` и продолжает обработку. При недоступном заголовке используется клиентский признак, иначе `side_source=unknown`.
- Все страницы читаются независимо. Front/continuation и несколько оборотов объединяются в порядке номеров. Одиночный оборот возвращает `recognized_data.back` со схемой `form15_acceptance_back_v1`, верхняя схема — `form15_order_v2`, поля отсутствующей лицевой стороны — `null`.
- Различающиеся значения повторных страниц сохраняются: первое остаётся в объединённом чтении, последующее — в `observed_fragment` записи `ambiguous` с привязкой к своей странице. Несовпадение номера лицевой стороны и оборота формирует `wrong_document` без удаления любого из номеров.
- [router_stroybat.py](../../docker/api/router_stroybat.py) и [validation_service.py](../../docker/api/services/validation_service.py) дедуплицируют замечания по полю и фотографии, сохраняя `page_number`, `source_photo_id` и фактическую сторону; прежнее поведение v1 без страничной привязки сохранено.
- [database.py](../../docker/api/database.py) сохраняет `detected_side` и `side_source` при записи чтения и при повторном использовании страниц замены. [Техническая инструкция](../technical_manual.md), [архитектура](../architecture.md) и [история API](../api_contract_changes.md) синхронизированы.

## 2. Закрывающие прогоны

| Команда | Exit status | Результат |
| --- | --- | --- |
| `.venv/bin/python -m pytest docker/api/tests/test_stroybat_v2.py docker/api/tests/test_ocr_pipeline.py docker/api/tests/test_ocr_parallel.py docker/api/tests/test_issues.py docker/api/tests/test_verification.py docker/api/tests/test_verification_api.py docker/api/tests/test_prompt_template.py -v` | 0 | **202 passed** за 6.23 с: все профильные OCR, стороны, конфликты, сверка и промпты. |
| `ACT_TEST_DATABASE_URL='postgresql://postgres@127.0.0.1:32770/postgres' ACT_TEST_POSTGRES_CONTAINER='act-processor-2005-pg-20261216' .venv/bin/python -m pytest docker/api/tests/ -v` | 0 | **357 passed, 15 warnings, без пропусков** за 23.83 с. |
| Тот же общий прогон `-q` после финального переименования `_merge_side_pages` | 0 | **357 passed, 15 warnings, без пропусков** за 21.28 с на окончательном срезе кода. |
| `.venv/bin/python -m pytest docker/api/tests/test_plan_process.py -v` | 0 | **13 passed** при карточке `в работе`; после закрытия выполнен отдельный финальный прогон. |
| `git diff --check` | 0 | Ошибок форматирования нет. |
| `docker rm -f act-processor-2005-pg-20261216` | 0 | Удалён только одноразовый контейнер карточки. |

Warnings относятся к закреплённым deprecation-уведомлениям зависимостей. Промежуточные несоответствия тестового адаптера сохранения и страничной дедупликации исправлены до закрывающих прогонов.

## 3. Подтверждённые сценарии и границы

- Заголовок переопределяет ошибочный клиентский `side`; результат содержит исходный и фактический признаки, `side_source=heading` и `side_mismatch` с фактической стороной.
- Неизвестная сторона даёт завершённое задание с `detected_side=null` и `side_unknown`, а не ошибку загрузки.
- Одиночный оборот, повторные лицевые стороны/обороты и continuation обрабатываются независимо и объединяются с корректными схемами.
- Для `ambiguous` и `wrong_document` проверены оба значения и привязка к странице/фотографии; одинаковые замечания качества на разных фотографиях не схлопываются.
- PostgreSQL сохраняет фактическую сторону и её источник; история замен и остальные backend/v1-сценарии проходят регрессию.
- Использовались только синтетические изображения, чтения и одноразовые БД. Реальная точность Qwen, HTTPS-стек и интеграция со Стройбатом относятся к последующим контурам 3.003, 5.002 и 5.005. Секреты и содержимое актов в evidence не включены.

## 4. Финальное закрытие

Карточка 2.005 переведена в `выполнено` с датой завершения `2026-12-16T13:42:08+03:00` и активным временем `18m`. После закрытия `python -m pytest docker/api/tests/test_plan_process.py -v` повторно завершился со статусом 0: **13 passed** за 0.14 с. Финальный `git diff --check` завершился со статусом 0.
