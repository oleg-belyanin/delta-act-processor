# Схемы актов

Система работает с одной формой за раз. Описание текущей формы — в одном месте:
`docker/api/services/form_schema.py` (поля, зоны листа, имена промптов, подписи полей).

## Текущая форма

```text
schema_version = form15_order_front_v1
act_type       = service_order
form_kind      = order_form15
form_number    = 15
```

Форма-15 двухсторонняя: лицевая сторона — «Заказ-наряд», оборот — «Акт о приеме выполненных работ».
Для каждой стороны своя схема, разметка и промпт; модель и обучающий датасет общие. В рабочем контуре
(API Стройбата) пока распознаётся только лицевая сторона; оборот размечается и проверяется для обучения.

| Что | Файл |
| --- | --- |
| Промпт распознавания | `stage1_demo/prompts/form15_order_front_prompt.txt` |
| Промпт чтения со справочником заявки | `stage1_demo/prompts/form15_verify_prompt.txt` |
| Вымышленный пример для промпта | `stage1_demo/prompts/form15_example.json` |
| Шаблон разметки | `stage1_demo/labels/template_form15_order_front.json` |
| Фото лицевых сторон (выровненные) | `stage1_demo/acts_train/` |
| Фото оборотов | `stage1_demo/acts_form15_back/` — те же номера файлов |

Отличия от Формы-13: номера без печатных префиксов `СЗ`/`ОБ`; есть договор и его дата, город, телефон,
исполнитель-организация и «в лице» исполнителя; нет чекбоксов, «Выполненных работ» и должности заказчика.

## Оборот: Форма-15, «Акт о приеме выполненных работ»

```text
schema_version = form15_acceptance_back_v1
act_type       = service_acceptance
form_kind      = acceptance_form15
form_number    = 15
```

Поля (порядок как на бланке): `act_date`, `executor_org`, `client`, `passport_series`, `passport_number`,
`order_number`, `order_date`, `contract_number`, `contract_date`, `cost_rub`, `cost_kop` (как написано: цифрами
или прописью, строкой), `defects_detected` (подчёркнуто «выявлены» — true, «не выявлены» — false), `defects_text`,
`warranty` (отмечен «ДА» — true), `executor_name`, `executor_signature_present`, `customer_name`,
`customer_signature_present`, `terms_contract_number`, `terms_contract_date` (рукописные в «Общих условиях»),
`terms_customer_name`, `terms_customer_signature_present` («ознакомлен и согласен» внизу листа), `stamp_present`.
Паспорт распознаётся (решение владельца 17.11.2026) и относится к особым персональным данным: см. `docs/security_overview.md`, раздел 5.

| Что | Файл |
| --- | --- |
| Промпт распознавания | `stage1_demo/prompts/form15_acceptance_back_prompt.txt` |
| Шаблон разметки | `stage1_demo/labels/template_form15_acceptance_back.json` |
| Разметка оборотов (вне git) | `stage1_demo/labels_back/NNN.json`; `meta.group` совпадает с лицевой стороной того же листа |
| Черновая разметка | `python scripts/stage1_back_prefill.py` (из `eval/form15_back_readings.json` и `form15_back_terms.json`) |
| Проверка человеком | `scripts/stage1_review_package.py` — одна книга на обе стороны; перенос `scripts/stage1_review_apply.py` |

В датасет (`scripts/stage1_build_dataset.py`, кнопка «Подготовить датасет») обе стороны идут в одни
`train.jsonl`/`val.jsonl`, у каждой записи свой промпт и путь к фото (`../acts_train/` и `../acts_form15_back/`).
Обе стороны одного листа попадают в одну часть train/val. На сервере обучения папка `acts_form15_back` лежит рядом
с `acts_train`.

## Архив: Форма-13

`form13_service_dk_delta_v2` выведена из работы 13.11.2026. Фото и разметка перенесены в
`stage1_demo/archive_form13/`, промпты и шаблон оставлены рядом с новыми. В датасет попадают только метки
с текущей `schema_version`, поэтому старая разметка обучению не мешает.

## Правило для следующих форм

```text
1 форма (или сторона листа) = 1 schema_version = 1 промпт = 1 шаблон разметки
```

Нельзя смешивать поля разных форм без версии схемы: модель вернёт правильный JSON, а backend или интерфейс
покажет его неправильно.
