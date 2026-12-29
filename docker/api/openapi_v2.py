from __future__ import annotations

import json
from copy import deepcopy
from typing import Any

from fastapi import APIRouter, Body, FastAPI
from fastapi.openapi.utils import get_openapi
from pydantic.json_schema import models_json_schema

from models_v2 import (
    ActResponse,
    ActResult,
    BackData,
    PageInput,
    ProcessActMultipart,
    RecognizedData,
    StroybatData,
    WebhookEvent,
)


V2_PATHS = ("/v2/process-act", "/v2/process-act/{request_id}", "/v2/docs", "/v2/openapi.json")
SCHEMA_NAMES = (
    "Identifier", "NullableIdentifier", "NullableDateTime", "NullableSha256", "TaskType", "ActType", "Side",
    "JobStatus", "VerificationStatus", "PageInput", "PageOutput", "StroybatItem", "StroybatData",
    "ProcessActMultipart", "ActResponse", "ActResult", "ApiError", "Issue", "RecognizedItem", "RecognitionIssue",
    "BackData", "RecognizedData", "WebhookEvent",
)

webhooks = APIRouter()


def _webhook_operation(event: WebhookEvent = Body(...)):
    return event


for event_type, summary, description in (
    (
        "job.completed",
        "Автоматический результат готов",
        "Отправляется после COMPLETED, включая ACCEPTED, PENDING_REVIEW и REJECTED. Полный результат доступен по status_url.",
    ),
    (
        "job.failed",
        "Обработка завершилась технической ошибкой",
        "Отправляется после перехода в FAILED. Сохранённое задание можно повторить; событие не содержит деталей распознанных данных.",
    ),
    (
        "verification.completed",
        "Оператор вынес окончательное решение",
        "Отправляется после APPROVED или REJECTED от оператора. Повторный review запрещён, результат доступен по status_url.",
    ),
):
    webhooks.add_api_route(
        f"/{event_type}",
        _webhook_operation,
        methods=["POST"],
        tags=["Acts"],
        summary=summary,
        description=description,
        response_model=None,
        responses={200: {"description": "Событие принято"}, 204: {"description": "Событие принято"}},
        openapi_extra={"security": []},
    )

def _response(description: str, *, example: dict | None = None, headers: dict | None = None) -> dict:
    media = {"schema": {"$ref": "#/components/schemas/ActResponse"}}
    if example is not None:
        media["example"] = example
    result = {
        "description": description,
        "content": {"application/json": media},
    }
    if headers is not None:
        result = {"description": description, "headers": headers, "content": result["content"]}
    return result


def _components_responses() -> dict:
    retry_after = {"required": True, "schema": {"type": "integer", "minimum": 1}}
    accepted_example = {
        "contract_version": "2.0",
        "request_id": "REQ-2026-000123",
        "engineer_id": "eng-42",
        "act_number": "СЗ12-20001",
        "task_type": 2,
        "replaces_request_id": None,
        "job_status": "QUEUED",
        "verification_status": None,
        "document_hash": "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
        "status_url": "/v2/process-act/REQ-2026-000123",
        "created_at": "2026-12-08T10:00:00Z",
        "started_at": None,
        "completed_at": None,
        "expires_at": None,
        "pages": [],
        "result": None,
        "error": None,
    }
    bad_request_example = {
        "contract_version": "2.0",
        "request_id": "REQ-2026-000123",
        "engineer_id": "eng-42",
        "act_number": "СЗ12-20001",
        "task_type": 2,
        "replaces_request_id": None,
        "job_status": None,
        "verification_status": None,
        "pages": [],
        "result": None,
        "error": {
            "code": "INVALID_PAGE_SET",
            "message": "Некорректные метаданные или набор страниц",
            "retryable": False,
            "page_number": None,
            "source_photo_id": None,
            "side": None,
        },
    }
    return {
        "ActCompleted": _response("Автоматическая обработка завершена с результатом ACCEPTED"),
        "ActStatus": _response(
            "Сохранённое состояние существующего задания, включая QUEUED, PROCESSING, COMPLETED и FAILED",
            example=deepcopy(accepted_example),
        ),
        "ActAccepted": _response(
            "Задание поставлено в очередь, обработка продолжается либо результат требует ручной проверки",
            headers={
                "Location": {
                    "description": "Относительный адрес опроса; присутствует для незавершённого задания",
                    "schema": {"type": "string", "example": "/v2/process-act/REQ-2026-000123"},
                },
                "Retry-After": {
                    "description": "Рекомендуемая задержка перед опросом в секундах",
                    "schema": {"type": "integer", "minimum": 1, "example": 2},
                },
            },
            example=accepted_example,
        ),
        "ActRejected": _response(
            "Автоматическая обработка завершена с бизнес-результатом REJECTED; не требует блокировки заявки"
        ),
        "BadRequest": _response(
            "INVALID_REQUEST, INVALID_PAGE_SET, MISSING_REQUIRED_PAGE или INVALID_STROYBAT_DATA",
            example=bad_request_example,
        ),
        "Unauthorized": _response("UNAUTHORIZED"),
        "NotFound": _response("REQUEST_NOT_FOUND или PHOTO_NOT_FOUND"),
        "Conflict": _response("REQUEST_ID_CONFLICT, REQUEST_NOT_READY или REVIEW_ALREADY_COMPLETED"),
        "Gone": _response("RESULT_EXPIRED; срок доступности результата истёк"),
        "RequestEntityTooLarge": _response("PAGE_TOO_LARGE или REQUEST_TOO_LARGE"),
        "UnsupportedMediaType": _response("INVALID_IMAGE, INVALID_IMAGE_TYPE или IMAGE_TOO_COMPLEX"),
        "QueueFull": _response("QUEUE_FULL", headers={"Retry-After": retry_after}),
        "ServiceUnavailable": _response(
            "MODEL_UNAVAILABLE или DB_UNAVAILABLE",
            headers={"Retry-After": {**deepcopy(retry_after), "schema": {"type": "integer", "minimum": 1, "example": 60}}},
        ),
    }


_SCHEMA_DESCRIPTIONS = {
    "Identifier": "Идентификатор длиной 1–100 символов: латинские буквы, цифры, точка, подчёркивание или дефис.",
    "NullableIdentifier": "Идентификатор в формате Identifier либо null, если значение неприменимо или запрос не удалось прочитать.",
    "NullableDateTime": "Дата и время в формате RFC 3339 либо null, если событие ещё не наступило или неприменимо.",
    "NullableSha256": "SHA-256 в виде 64 строчных шестнадцатеричных символов либо null до расчёта содержимого.",
    "TaskType": "Тип заявки Стройбата: 1 — МЗ, 2 — СЗ, 3 — РЗ, 4 — ОЗ.",
    "ActType": "Вид документа; в текущей версии поддерживается только service_order.",
    "Side": "Сторона страницы: front, back или continuation; null означает, что сторона неизвестна.",
    "JobStatus": "Техническое состояние: QUEUED, PROCESSING, COMPLETED или FAILED; null для ошибки до создания задания.",
    "VerificationStatus": "Результат сверки: ACCEPTED, PENDING_REVIEW или REJECTED; null до получения результата.",
    "PageInput": "Метаданные одной отправляемой фотографии; порядок элемента в pages определяет соответствующий файл files.",
    "PageOutput": "Сохранённые сведения о странице, включая переданные и определённые сервисом признаки.",
    "StroybatItem": "Позиция эталонной заявки: код, наименование, количество и стоимость.",
    "StroybatData": "Эталон заявки Стройбата, с которым сравниваются распознанные данные акта.",
    "ProcessActMultipart": "Multipart-запрос с реквизитами, JSON-метаданными и файлами страниц в порядке массива pages.",
    "ActResponse": "Единый ответ API v2 для приёма, опроса и ошибок; отсутствующие или неприменимые значения представлены null.",
    "ActResult": "Результат распознавания и бизнес-сверки с замечаниями и сведениями о ручной проверке.",
    "ApiError": "Стабильный код и человекочитаемое описание ошибки с контекстом страницы, если он известен.",
    "Issue": "Замечание или расхождение, связанное с полем и конкретной фотографией.",
    "RecognizedItem": "Позиция работ или материалов, прочитанная из акта без автоматической подстановки эталона.",
    "RecognitionIssue": "Проблема чтения поля или качества изображения с указанием причины и страницы.",
    "BackData": "Поля оборотной стороны Формы-15; персональные данные передаются только в авторизованном ответе.",
    "RecognizedData": "Данные лицевой стороны и при наличии оборота, полученные из OCR без изменения исходных значений.",
    "WebhookEvent": "Минимальное подписанное уведомление без фотографий и распознанных полей.",
}

_FIELD_DESCRIPTIONS = {
    "PageInput": {
        "file_key": "Уникальный логический идентификатор страницы внутри отправки; не является именем multipart-поля.",
        "source_photo_id": "Уникальный идентификатор конкретной фотографии в Стройбате или Дельтаграме.",
        "replaces_photo_id": "Идентификатор заменяемой прежней фотографии; null для обычной загрузки.",
        "number": "Порядковый номер от 1 без пропусков; определяет порядок обработки и объединения.",
        "document_type": "Тип документа, определённый Стройбатом по QR-коду или существующим признакам.",
        "document_subtype": "Подтип документа, определённый Стройбатом до отправки.",
        "side": "Ожидаемая сторона: front, back, continuation либо null, если она неизвестна.",
        "required": "Пояснение клиента о необходимости страницы; на первом этапе не делает её обязательной.",
    },
    "PageOutput": {
        "number": "Порядковый номер страницы в документе.",
        "source_photo_id": "Идентификатор текущей фотографии в Стройбате или Дельтаграме.",
        "replaces_photo_id": "Идентификатор прежней фотографии, если эта страница является заменой.",
        "document_type": "Переданный Стройбатом тип документа.",
        "document_subtype": "Переданный Стройбатом подтип документа.",
        "side": "Переданная клиентом сторона либо null.",
        "detected_side": "Фактическая сторона по заголовку документа либо null, если определить её не удалось.",
        "side_source": "Источник фактической стороны: client, heading или unknown.",
        "file_key": "Логический идентификатор страницы, сохранённый из запроса.",
        "sha256": "SHA-256 содержимого сохранённого изображения.",
        "status": "Состояние страницы: UPLOADED до чтения или PROCESSED после сохранения результата OCR.",
    },
    "StroybatItem": {
        "code": "Код позиции из связанного документа или заявки.",
        "name": "Наименование работы, услуги или материала.",
        "quantity": "Количество в единицах измерения позиции.",
        "price": "Цена за единицу без вычисления по итогу.",
        "total": "Итоговая стоимость позиции.",
    },
    "StroybatData": {
        "schema": "Неизменный идентификатор версии эталона: stroybat_reference_v1.",
        "act_number": "Номер заявки NAV с исходным префиксом; совпадает с верхнеуровневым act_number.",
        "date": "Дата заявки в формате ДД.ММ.ГГГГ либо null.",
        "client": "Фактический клиент из карточки объекта NAV либо null.",
        "object_number": "Номер объекта NAV либо null.",
        "contract_number": "Номер договора, связанного с заявкой, либо null.",
        "address": "Адрес объекта; почтовый индекс при сравнении игнорируется.",
        "executor_org": "Юридическое лицо исполнителя по договору либо null.",
        "grand_total": "Итоговая стоимость по связанному коммерческому предложению либо null.",
        "items": "Массив эталонных позиций заявки либо null, если перечень отсутствует.",
    },
    "ProcessActMultipart": {
        "request_id": "Уникальный идентификатор отправки; повтор с тем же содержимым обслуживается идемпотентно.",
        "engineer_id": "Непустой идентификатор исполнителя заявки в Стройбате.",
        "act_number": "Номер заявки NAV в исходном виде, включая префикс.",
        "task_type": "Тип заявки: 1 — МЗ, 2 — СЗ, 3 — РЗ, 4 — ОЗ.",
        "act_type": "Вид документа; по умолчанию и единственное поддерживаемое значение — service_order.",
        "pages": "JSON-массив объектов PageInput; индекс элемента связывает его с файлом files того же индекса.",
        "files": "Повторяемые JPEG, PNG или WebP; files[i] соответствует pages[i], всего от 1 до 10 файлов.",
        "stroybat_data": "JSON-объект StroybatData с обязательной схемой stroybat_reference_v1.",
        "replaces_request_id": "Прежний request_id при замене фотографии; null для первичной отправки.",
    },
    "ActResponse": {
        "contract_version": "Версия формата ответа; всегда 2.0.",
        "request_id": "Идентификатор отправки либо null, если запрос не удалось прочитать.",
        "engineer_id": "Идентификатор исполнителя из запроса либо null.",
        "act_number": "Номер заявки из запроса с сохранённым префиксом либо null.",
        "task_type": "Тип заявки из запроса либо null, если значение не удалось принять.",
        "replaces_request_id": "Ссылка на прежнюю отправку при замене либо null.",
        "job_status": "Техническое состояние задания либо null для ошибки до его создания.",
        "verification_status": "Бизнес-результат сверки либо null до его получения.",
        "document_hash": "SHA-256 канонического описания упорядоченных страниц и их содержимого.",
        "status_url": "Относительный URL опроса этого задания.",
        "created_at": "Время создания задания в UTC.",
        "started_at": "Время начала активной обработки либо null в очереди.",
        "completed_at": "Время завершения обработки либо null для незавершённого задания.",
        "expires_at": "Срок доступности результата: три календарных месяца после соответствующей ревизии.",
        "pages": "Упорядоченный массив PageOutput с состоянием каждой страницы.",
        "result": "Объект ActResult после обработки либо null, если результата ещё нет.",
        "error": "Объект ApiError при ошибке либо null для штатного ответа.",
    },
    "ActResult": {
        "message": "Краткое человекочитаемое описание итога обработки.",
        "confidence": "Относительная оценка надёжности OCR от 0 до 0.99; это не вероятность правильности.",
        "recognized_data": "Распознанные поля лицевой и оборотной сторон в схеме RecognizedData.",
        "issues": "Публичные замечания и расхождения с привязкой к страницам.",
        "comparison_issues": "Детальный список расхождений распознанных и эталонных значений.",
        "validation_warnings": "Предупреждения проверки, которые не изменяют исходные распознанные значения.",
        "rejection_reasons": "Причины бизнес-отклонения; пустой массив для ACCEPTED и PENDING_REVIEW.",
        "validated_at": "Время выполнения автоматической сверки.",
        "reviewed_at": "Время окончательного решения оператора либо null.",
        "review_status": "Решение оператора APPROVED или REJECTED; null до ручной проверки.",
    },
    "ApiError": {
        "code": "Машиночитаемый стабильный код ошибки для программной обработки.",
        "message": "Человекочитаемая причина ошибки без секретов и персональных данных.",
        "retryable": "true означает, что повтор позже допустим; false требует исправления запроса или данных.",
        "page_number": "Номер страницы, вызвавшей ошибку, либо null для общей ошибки запроса.",
        "source_photo_id": "Идентификатор связанной фотографии либо null.",
        "side": "Сторона связанной страницы либо null.",
    },
    "Issue": {
        "field": "Путь к полю результата, например contract_number или back.passport_series; null для общего замечания.",
        "code": "Стабильная причина замечания, например submitted_mismatch, side_mismatch или reference_missing.",
        "severity": "Влияние на результат: error, warning или info.",
        "message": "Человекочитаемое описание замечания.",
        "page_number": "Номер страницы, к которой относится замечание, либо null.",
        "source_photo_id": "Идентификатор связанной фотографии либо null.",
        "side": "Фактическая или переданная сторона связанной страницы либо null.",
    },
    "RecognizedItem": {
        "code": "Код позиции, прочитанный из акта, либо null.",
        "name": "Наименование позиции как на бланке либо null.",
        "unit": "Единица измерения как на бланке либо null.",
        "price": "Цена за единицу, прочитанная из акта, либо null.",
        "quantity": "Количество, прочитанное из акта, либо null.",
        "total": "Стоимость позиции, прочитанная из акта, либо null.",
    },
    "RecognitionIssue": {
        "field": "Поле, которое не удалось прочитать однозначно, либо null для проблемы изображения.",
        "reason": "Причина: missing, unreadable, partial, ambiguous, cropped, glare, blur и другие контрактные значения.",
        "observed_fragment": "Небольшой прочитанный фрагмент, помогающий оператору проверить поле, либо null.",
        "message": "Человекочитаемое описание проблемы распознавания.",
        "page_number": "Номер страницы с проблемой либо null.",
        "source_photo_id": "Идентификатор фотографии с проблемой либо null.",
        "side": "Сторона страницы с проблемой либо null.",
    },
    "BackData": {
        "schema_version": "Версия структуры оборотной стороны: form15_acceptance_back_v1.",
        "act_date": "Дата акта приёмки как на бланке либо null.",
        "executor_org": "Организация исполнителя как на бланке либо null.",
        "client": "Наименование заказчика как на бланке либо null.",
        "passport_series": "Серия паспорта физического лица-исполнителя либо null.",
        "passport_number": "Номер паспорта физического лица-исполнителя либо null.",
        "order_number": "Номер заказ-наряда с оборотной стороны либо null.",
        "order_date": "Дата заказ-наряда с оборотной стороны либо null.",
        "contract_number": "Номер договора с оборотной стороны либо null.",
        "contract_date": "Дата договора с оборотной стороны либо null.",
        "cost_rub": "Стоимость в рублях цифрами или прописью, как на бланке, либо null.",
        "cost_kop": "Стоимость в копейках цифрами или прописью, как на бланке, либо null.",
        "defects_detected": "Признак обнаруженных недостатков; null, если он не прочитан.",
        "defects_text": "Описание недостатков как на бланке либо null.",
        "warranty": "Признак гарантийных обязательств; null, если он не прочитан.",
        "executor_name": "ФИО представителя исполнителя либо null.",
        "executor_signature_present": "Наличие подписи исполнителя: true, false или null.",
        "customer_name": "ФИО представителя заказчика либо null.",
        "customer_signature_present": "Наличие подписи заказчика: true, false или null.",
        "terms_contract_number": "Номер договора в блоке общих условий либо null.",
        "terms_contract_date": "Дата договора в блоке общих условий либо null.",
        "terms_customer_name": "Представитель заказчика в блоке общих условий либо null.",
        "terms_customer_signature_present": "Подпись заказчика в блоке общих условий: true, false или null.",
        "stamp_present": "Наличие печати: true, false или null.",
    },
    "RecognizedData": {
        "schema_version": "Версия структуры распознанной лицевой стороны: form15_order_v2.",
        "act_type": "Вид распознанного документа; поддерживается service_order.",
        "form_kind": "Вид формы; для этого API — order_form15.",
        "form_number": "Номер формы; всегда 15.",
        "act_number": "Номер как на бланке, без добавления префикса из заявки, либо null.",
        "contract_number": "Номер договора как на бланке либо null.",
        "contract_date": "Дата договора как на бланке либо null.",
        "city": "Город составления документа либо null.",
        "date": "Дата документа как на бланке либо null.",
        "client": "Наименование заказчика как на бланке либо null.",
        "object_number": "Номер объекта как на бланке либо null.",
        "contact_phone": "Контактный телефон как на бланке либо null.",
        "address": "Адрес объекта как на бланке либо null.",
        "customer_person_name": "Представитель заказчика как на бланке либо null.",
        "executor_org": "Организация исполнителя как на бланке либо null.",
        "executor_person_name": "Представитель исполнителя как на бланке либо null.",
        "items": "Массив позиций RecognizedItem либо null, если перечень не прочитан.",
        "grand_total": "Итоговая стоимость как на бланке либо null.",
        "executor_name": "ФИО исполнителя в зоне подписи либо null.",
        "executor_signature_present": "Наличие подписи исполнителя: true, false или null.",
        "customer_name": "ФИО заказчика в зоне подписи либо null.",
        "customer_signature_present": "Наличие подписи заказчика: true, false или null.",
        "stamp_present": "Наличие печати: true, false или null.",
        "back": "Объект BackData при наличии оборотной стороны либо null.",
        "field_issues": "Проблемы чтения отдельных полей с привязкой к страницам.",
        "image_quality_issues": "Замечания о качестве изображения с привязкой к страницам.",
        "raw_values": "Дополнительные исходные значения OCR для диагностики; не заменяют нормализованные поля.",
    },
    "WebhookEvent": {
        "event_id": "UUID события для дедупликации повторных доставок.",
        "event_type": "Тип события: job.completed, job.failed или verification.completed.",
        "request_id": "Идентификатор задания, к которому относится событие.",
        "status_url": "Относительный URL для получения полного результата после авторизации.",
        "job_status": "Техническое состояние на момент события: COMPLETED или FAILED.",
        "verification_status": "Бизнес-результат на момент события либо null.",
        "occurred_at": "Время формирования события в формате RFC 3339.",
    },
}

_STROYBAT_DATA_EXAMPLE = {
    "schema": "stroybat_reference_v1",
    "act_number": "СЗ12-20001",
    "date": "07.12.2026",
    "client": "ООО Клиент фактический",
    "object_number": "137-8104",
    "contract_number": "98-2602-10001",
    "address": "г. Москва, ул. Ленина, д. 15",
    "executor_org": "ООО Подрядчик",
    "grand_total": 3000,
    "items": [{"code": "УСЛ-02-23", "name": "Замена батарейки", "quantity": 2, "price": 1500, "total": 3000}],
}

_SCHEMA_EXAMPLES = {
    "StroybatData": _STROYBAT_DATA_EXAMPLE,
    "PageInput": {
        "file_key": "page_1", "source_photo_id": "photo-1001", "replaces_photo_id": None,
        "number": 1, "document_type": "act", "document_subtype": "form15", "side": "front", "required": None,
    },
    "ApiError": {
        "code": "INVALID_PAGE_SET", "message": "Число файлов files должно совпадать с числом элементов pages",
        "retryable": False, "page_number": None, "source_photo_id": None, "side": None,
    },
    "WebhookEvent": {
        "event_id": "4e3b0e6c-0b8f-4f87-9f6d-2f2eb06d0ec2", "event_type": "job.completed",
        "request_id": "REQ-2026-000123", "status_url": "/v2/process-act/REQ-2026-000123",
        "job_status": "COMPLETED", "verification_status": "ACCEPTED", "occurred_at": "2026-12-16T12:00:00Z",
    },
}


def _document_schemas(schemas: dict) -> None:
    for name, description in _SCHEMA_DESCRIPTIONS.items():
        schemas[name]["description"] = description
    for name, fields in _FIELD_DESCRIPTIONS.items():
        properties = schemas[name]["properties"]
        for field, description in fields.items():
            properties[field]["description"] = description
    for name, example in _SCHEMA_EXAMPLES.items():
        schemas[name]["example"] = example


def _normalise_schema(value: Any) -> Any:
    if isinstance(value, list):
        return [_normalise_schema(item) for item in value]
    if not isinstance(value, dict):
        return value
    result = {}
    for key, item in value.items():
        if key in ("title", "default"):
            continue
        if key in ("minimum", "maximum") and isinstance(item, float) and item.is_integer():
            item = int(item)
        result["oneOf" if key == "anyOf" else key] = _normalise_schema(item)

    alternatives = result.get("oneOf")
    if isinstance(alternatives, list) and len(alternatives) == 2:
        null_branch = next((item for item in alternatives if item == {"type": "null"}), None)
        other = next((item for item in alternatives if item != {"type": "null"}), None)
        if null_branch is not None and other is not None and "$ref" not in other and "type" in other:
            result.pop("oneOf")
            result.update(other)
            result["type"] = [other["type"], "null"]

    enum = result.get("enum")
    if enum and "type" not in result and None in enum:
        sample = next(item for item in enum if item is not None)
        result["type"] = [{bool: "boolean", int: "integer", float: "number", str: "string"}[type(sample)], "null"]

    if "$ref" in result and len(result) > 1:
        reference = result.pop("$ref")
        result = {"allOf": [{"$ref": reference}], **result}
    return result


def _component_refs(value: Any) -> Any:
    if isinstance(value, list):
        return [_component_refs(item) for item in value]
    if isinstance(value, dict):
        return {
            key: item.replace("#/$defs/", "#/components/schemas/") if key == "$ref" else _component_refs(item)
            for key, item in value.items()
        }
    return value


def _multipart_schema() -> dict:
    _, generated = models_json_schema([
        (ActResponse, "serialization"),
        (ActResult, "serialization"),
        (RecognizedData, "serialization"),
        (BackData, "serialization"),
        (ProcessActMultipart, "validation"),
        (PageInput, "validation"),
        (StroybatData, "validation"),
        (WebhookEvent, "validation"),
    ])
    definitions = _component_refs(generated["$defs"])
    schema = definitions["ProcessActMultipart"]
    schema["description"] = "Файлы передаются повторяемым полем files; files[i] соответствует pages[i] в том же порядке"
    schema["properties"]["files"]["items"] = {"type": "string", "format": "binary"}
    schema["properties"]["pages"]["contentSchema"] = {
        "type": "array", "minItems": 1, "maxItems": 10,
        "items": {"$ref": "#/components/schemas/PageInput"},
    }
    schema["properties"]["pages"].pop("contentMediaType", None)
    schema["properties"]["stroybat_data"]["contentSchema"] = {"$ref": "#/components/schemas/StroybatData"}
    schema["properties"]["stroybat_data"].pop("contentMediaType", None)
    schema["properties"]["stroybat_data"]["example"] = json.dumps(_STROYBAT_DATA_EXAMPLE, ensure_ascii=False)
    return {"definitions": definitions, "schema": schema}


def build_v2_openapi(app: FastAPI) -> dict:
    schema = get_openapi(
        title="API интеграции со Стройбатом v2",
        version="2.0.0",
        openapi_version="3.1.0",
        routes=app.routes,
        webhooks=webhooks.routes,
    )
    schema["paths"] = {path: schema["paths"][path] for path in V2_PATHS}
    schema["info"]["description"] = (
        "## Назначение\n"
        "API принимает фотографии Формы-15, распознаёт их и сравнивает с эталонными данными заявки Стройбата. "
        "Поддерживаются лицевая и оборотная стороны, продолжения и несколько фотографий одного типа.\n\n"
        "## Основной сценарий\n"
        "1. Отправьте `POST /v2/process-act` с реквизитами, `pages`, эталоном и файлами `files`.\n"
        "2. По умолчанию API возвращает `202` и `status_url`; параметр `wait=true` позволяет ожидать результат.\n"
        "3. Получите результат через `GET status_url` или принимайте подписанные webhook.\n"
        "4. Для замены передайте новый `request_id`, `replaces_request_id` и `replaces_photo_id` у страницы.\n\n"
        "## Авторизация и данные\n"
        "Рабочие методы требуют `Authorization: Bearer <API_KEY>`. Документация и схема доступны без ключа. "
        "Webhook содержит только идентификаторы и статус; полный результат запрашивается отдельно.\n\n"
        "## Первый этап\n"
        "Результат используется для отчётности и не блокирует работу инженера. Максимум 10 страниц, "
        "20 МБ на страницу и 100 МБ файлов на отправку. Нормативное описание: `docs/stroybat_api_contract_v2.md`."
    )
    schema["servers"] = [{"url": "/", "description": "Текущий адрес сервиса распознавания (по умолчанию HTTPS)"}]
    schema["tags"] = [
        {
            "name": "Acts",
            "description": "Отправка одного или нескольких изображений, опрос состояния и уведомления о готовности результата.",
        },
        {
            "name": "Documentation",
            "description": "Локальная RapiDoc-документация и машиночитаемая OpenAPI 3.1-схема только для интеграционного API v2.",
        },
    ]
    schema["security"] = [{"BearerAuth": []}]

    post = schema["paths"]["/v2/process-act"]["post"]
    post["description"] += (
        "\n\n### Порядок multipart-полей\n"
        "`pages` и `stroybat_data` содержат JSON в текстовых полях. Каждый файл передаётся отдельной частью "
        "с одинаковым именем `files`: первый файл описывается `pages[0]`, второй — `pages[1]` и так далее.\n\n"
        "### Повторы и результат\n"
        "Неизменный повтор с тем же `request_id` возвращает существующее задание без нового OCR. Изменение "
        "содержимого или неизменяемых реквизитов возвращает `409 REQUEST_ID_CONFLICT`. Бизнес-результат "
        "`REJECTED` передаётся с HTTP 422, а `PENDING_REVIEW` — с HTTP 202 и не является технической ошибкой."
    )
    post["parameters"] = [{
        "name": "wait",
        "in": "query",
        "required": False,
        "description": "Ожидать автоматический результат до API_V2_WAIT_TIMEOUT; не ожидает решения оператора",
        "schema": {"type": "boolean", "default": False},
    }]
    post["responses"] = {
        status: {"$ref": f"#/components/responses/{name}"}
        for status, name in (
            ("200", "ActCompleted"), ("202", "ActAccepted"), ("400", "BadRequest"),
            ("401", "Unauthorized"), ("404", "NotFound"), ("409", "Conflict"), ("410", "Gone"),
            ("413", "RequestEntityTooLarge"), ("415", "UnsupportedMediaType"), ("422", "ActRejected"),
            ("429", "QueueFull"), ("503", "ServiceUnavailable"),
        )
    }

    get = schema["paths"]["/v2/process-act/{request_id}"]["get"]
    get["description"] += (
        " Для QUEUED и PROCESSING поле `result` равно null; после COMPLETED оно содержит ActResult. "
        "После истечения срока хранения возвращается 410 RESULT_EXPIRED."
    )
    get["parameters"] = [{
        "name": "request_id",
        "in": "path",
        "required": True,
        "schema": {"type": "string", "pattern": "^[A-Za-z0-9._-]{1,100}$"},
        "example": "REQ-2026-000123",
    }]
    get["responses"] = {
        status: {"$ref": f"#/components/responses/{name}"}
        for status, name in (
            ("200", "ActStatus"), ("401", "Unauthorized"), ("404", "NotFound"),
            ("410", "Gone"), ("503", "ServiceUnavailable"),
        )
    }

    docs = schema["paths"]["/v2/docs"]["get"]
    docs.pop("parameters", None)
    docs["security"] = []
    docs["responses"] = {
        "200": {"description": "RapiDoc с древовидными схемами, поиском, примерами и TRY", "content": {"text/html": {"schema": {"type": "string"}}}},
    }
    openapi = schema["paths"]["/v2/openapi.json"]["get"]
    openapi.pop("parameters", None)
    openapi["security"] = []
    openapi["responses"] = {
        "200": {
            "description": "OpenAPI 3.1 schema",
            "content": {"application/json": {"schema": {"type": "object", "additionalProperties": True}}},
        },
    }

    schema["webhooks"] = {key.removeprefix("/"): value for key, value in schema["webhooks"].items()}
    for operation in schema["webhooks"].values():
        operation = operation["post"]
        operation.pop("operationId", None)
        operation["parameters"] = [
            {"$ref": "#/components/parameters/EventIdHeader"},
            {"$ref": "#/components/parameters/EventTimestampHeader"},
            {"$ref": "#/components/parameters/EventSignatureHeader"},
        ]
        operation["responses"] = {
            "200": {"description": "Событие принято"},
            "204": {"description": "Событие принято"},
        }
        if operation.get("description") is None:
            operation.pop("description", None)

    multipart = _multipart_schema()
    schemas = _component_refs({
        **schema["components"]["schemas"], **multipart["definitions"], "ProcessActMultipart": multipart["schema"],
    })
    schemas["ActResponse"]["properties"]["result"] = {
        "oneOf": [{"$ref": "#/components/schemas/ActResult"}, {"type": "null"}],
    }
    schemas["ActResult"]["properties"]["recognized_data"] = {"$ref": "#/components/schemas/RecognizedData"}
    schemas["RecognizedData"]["properties"]["back"] = {
        "oneOf": [{"$ref": "#/components/schemas/BackData"}, {"type": "null"}],
    }
    schema["components"] = {
        "securitySchemes": {
            "BearerAuth": {
                "type": "http",
                "scheme": "bearer",
                "bearerFormat": "API_KEY",
                "description": "Тот же интеграционный ключ, что и для прежнего /process-act",
            },
        },
        "parameters": {
            "EventIdHeader": {
                "name": "X-Act-Event-Id", "in": "header", "required": True,
                "description": "UUID события; повторная доставка сохраняет значение для дедупликации",
                "schema": {"type": "string", "format": "uuid"},
            },
            "EventTimestampHeader": {
                "name": "X-Act-Timestamp", "in": "header", "required": True,
                "description": "Unix seconds; получатель проверяет свежесть",
                "schema": {"type": "string", "pattern": "^[0-9]+$"},
            },
            "EventSignatureHeader": {
                "name": "X-Act-Signature", "in": "header", "required": True,
                "description": 'sha256=hex(HMAC_SHA256(secret, timestamp + "." + raw_request_body))',
                "schema": {"type": "string", "pattern": "^sha256=[a-f0-9]{64}$"},
            },
        },
        "responses": _components_responses(),
        "schemas": {
            name: _normalise_schema(schemas[name])
            for name in SCHEMA_NAMES
        },
    }
    schema["components"]["schemas"]["ActType"]["default"] = "service_order"
    _document_schemas(schema["components"]["schemas"])
    return schema


def get_v2_openapi(app: FastAPI) -> dict:
    if getattr(app.state, "v2_openapi_schema", None) is None:
        app.state.v2_openapi_schema = build_v2_openapi(app)
    return app.state.v2_openapi_schema
