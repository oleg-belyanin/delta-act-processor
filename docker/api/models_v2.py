from __future__ import annotations

from typing import Annotated, Any, Literal, TypeAliasType
from uuid import UUID

from fastapi import UploadFile
from pydantic import BaseModel, ConfigDict, Field, SkipValidation, WithJsonSchema


Identifier = TypeAliasType(
    "Identifier",
    Annotated[str, Field(pattern=r"^[A-Za-z0-9._-]{1,100}$")],
)
NullableIdentifier = TypeAliasType("NullableIdentifier", Identifier | None)
NullableDateTime = TypeAliasType(
    "NullableDateTime",
    Annotated[str | None, WithJsonSchema({"type": ["string", "null"], "format": "date-time"})],
)
NullableSha256 = TypeAliasType(
    "NullableSha256",
    Annotated[str | None, WithJsonSchema({"type": ["string", "null"], "pattern": "^[a-f0-9]{64}$"})],
)
TaskType = TypeAliasType(
    "TaskType",
    Annotated[Literal[1, 2, 3, 4], Field(description="1 — МЗ, 2 — СЗ, 3 — РЗ, 4 — ОЗ")],
)
ActType = TypeAliasType(
    "ActType",
    Annotated[
        Literal["service_order"],
        WithJsonSchema({"type": "string", "enum": ["service_order"], "default": "service_order"}),
    ],
)
Side = TypeAliasType(
    "Side",
    Annotated[
        Literal["front", "back", "continuation", None],
        WithJsonSchema({"type": ["string", "null"], "enum": ["front", "back", "continuation", None]}),
    ],
)
JobStatus = TypeAliasType(
    "JobStatus",
    Annotated[
        Literal["QUEUED", "PROCESSING", "COMPLETED", "FAILED", None],
        WithJsonSchema({
            "type": ["string", "null"],
            "enum": ["QUEUED", "PROCESSING", "COMPLETED", "FAILED", None],
        }),
    ],
)
VerificationStatus = TypeAliasType(
    "VerificationStatus",
    Annotated[
        Literal["ACCEPTED", "PENDING_REVIEW", "REJECTED", None],
        WithJsonSchema({
            "type": ["string", "null"],
            "enum": ["ACCEPTED", "PENDING_REVIEW", "REJECTED", None],
        }),
    ],
)
DateTimeString = Annotated[str, WithJsonSchema({"type": "string", "format": "date-time"})]


class PageInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    file_key: Identifier
    source_photo_id: Annotated[
        Identifier,
        Field(description="Уникальный идентификатор конкретной фотографии в Стройбате/Дельтаграме"),
    ]
    replaces_photo_id: NullableIdentifier = None
    number: int = Field(ge=1, strict=True)
    document_type: str = Field(
        min_length=1,
        description="Тип, определённый по QR-коду или существующим признакам фотографии",
    )
    document_subtype: str = Field(min_length=1)
    side: Side = None
    required: bool | None = Field(
        default=None,
        strict=True,
        description="Пояснение клиента; на первом этапе не делает сторону обязательной",
    )


class ApiError(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: Literal[
        "INVALID_REQUEST", "INVALID_PAGE_SET", "MISSING_REQUIRED_PAGE", "INVALID_STROYBAT_DATA",
        "UNAUTHORIZED", "REQUEST_NOT_FOUND", "PHOTO_NOT_FOUND", "REQUEST_ID_CONFLICT",
        "REQUEST_NOT_READY", "REVIEW_ALREADY_COMPLETED", "RESULT_EXPIRED", "PAGE_TOO_LARGE",
        "REQUEST_TOO_LARGE", "INVALID_IMAGE", "INVALID_IMAGE_TYPE", "IMAGE_TOO_COMPLEX",
        "QUEUE_FULL", "DB_UNAVAILABLE", "MODEL_UNAVAILABLE",
    ]
    message: str
    retryable: bool
    page_number: int | None = Field(ge=1)
    source_photo_id: NullableIdentifier
    side: Side


class PageOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    number: int = Field(ge=1)
    source_photo_id: Identifier
    replaces_photo_id: NullableIdentifier
    document_type: str
    document_subtype: str
    side: Side
    detected_side: Side
    side_source: Literal["client", "heading", "unknown"]
    file_key: Identifier
    sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    status: Literal["UPLOADED", "PROCESSED"]


class Issue(BaseModel):
    model_config = ConfigDict(extra="forbid")

    field: str | None
    code: str = Field(examples=["submitted_mismatch", "reference_missing", "side_mismatch", "side_unknown", "wrong_document"])
    severity: Literal["error", "warning", "info"]
    message: str
    page_number: int | None = Field(ge=1)
    source_photo_id: NullableIdentifier
    side: Side


class ActResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    message: str
    confidence: float = Field(
        ge=0,
        le=0.99,
        description="Относительная оценка надёжности, не вероятность правильности",
    )
    recognized_data: SkipValidation[RecognizedData]
    issues: list[SkipValidation[Issue]]
    comparison_issues: list[SkipValidation[Issue]]
    validation_warnings: list[str]
    rejection_reasons: list[str]
    validated_at: DateTimeString
    reviewed_at: NullableDateTime
    review_status: Literal["APPROVED", "REJECTED", None]


class ActResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    contract_version: Literal["2.0"]
    request_id: NullableIdentifier
    engineer_id: str | None
    act_number: str | None
    task_type: TaskType | None
    replaces_request_id: NullableIdentifier
    job_status: JobStatus
    verification_status: VerificationStatus
    document_hash: NullableSha256 = None
    status_url: str | None = None
    created_at: NullableDateTime = None
    started_at: NullableDateTime = None
    completed_at: NullableDateTime = None
    expires_at: Annotated[
        NullableDateTime,
        Field(default=None, description="Три календарных месяца после completed_at или последней ревизии"),
    ] = None
    pages: list[PageOutput]
    result: Any
    error: ApiError | None


class StroybatItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str | None = None
    name: str | None = None
    quantity: float | None = Field(default=None, strict=True)
    price: float | None = Field(default=None, strict=True)
    total: float | None = Field(default=None, strict=True)


class StroybatData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["stroybat_reference_v1"] = Field(alias="schema")
    act_number: str = Field(
        min_length=1,
        description="Номер из NAV с исходным префиксом; совпадает с верхнеуровневым act_number",
    )
    date: str | None = Field(description="Дата заявки в формате ДД.ММ.ГГГГ")
    client: str | None = Field(description="Клиент фактический из карточки объекта NAV")
    object_number: str | None
    contract_number: str | None = Field(description="Номер связанного договора")
    address: str | None = Field(description="При сравнении почтовый индекс игнорируется")
    executor_org: str | None = Field(description="Юридическое лицо исполнителя по договору")
    grand_total: float | None = Field(strict=True, description="Итоговая стоимость по связанному КП")
    items: list[StroybatItem] | None


class ProcessActMultipart(BaseModel):
    model_config = ConfigDict(extra="forbid")

    request_id: Identifier
    engineer_id: str = Field(min_length=1)
    act_number: str = Field(min_length=1, description="Номер заявки NAV без удаления префикса")
    task_type: TaskType
    act_type: ActType = "service_order"
    pages: str = Field(
        description="JSON-массив метаданных страниц",
        json_schema_extra={
            "contentMediaType": "application/json",
            "example": '[{"file_key":"page_1","source_photo_id":"photo-1001","number":1,'
                       '"document_type":"act","document_subtype":"form15","side":"front"}]',
        },
    )
    files: list[UploadFile] = Field(
        min_length=1,
        max_length=10,
        description="Файлы страниц в порядке массива pages; число файлов должно совпадать с числом его элементов",
    )
    stroybat_data: str = Field(
        description="JSON-объект эталона заявки",
        json_schema_extra={"contentMediaType": "application/json"},
    )
    replaces_request_id: NullableIdentifier = None


class RecognizedItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str | None
    name: str | None
    unit: str | None
    price: float | None
    quantity: float | None
    total: float | None


class RecognitionIssue(BaseModel):
    model_config = ConfigDict(extra="forbid")

    field: str | None
    reason: Literal[
        "missing", "unreadable", "partial", "ambiguous", "signature_only", "cropped", "glare", "blur",
        "wrong_document", None,
    ]
    observed_fragment: str | None
    message: str
    page_number: int | None = Field(ge=1)
    source_photo_id: NullableIdentifier
    side: Side


class BackData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["form15_acceptance_back_v1"]
    act_date: str | None
    executor_org: str | None
    client: str | None
    passport_series: str | None
    passport_number: str | None
    order_number: str | None
    order_date: str | None
    contract_number: str | None
    contract_date: str | None
    cost_rub: str | None = Field(description="Значение как на бланке, цифрами или прописью")
    cost_kop: str | None = Field(description="Значение как на бланке, цифрами или прописью")
    defects_detected: bool | None
    defects_text: str | None
    warranty: bool | None
    executor_name: str | None
    executor_signature_present: bool | None
    customer_name: str | None
    customer_signature_present: bool | None
    terms_contract_number: str | None
    terms_contract_date: str | None
    terms_customer_name: str | None
    terms_customer_signature_present: bool | None
    stamp_present: bool | None


class RecognizedData(BaseModel):
    model_config = ConfigDict(extra="allow")

    schema_version: Literal["form15_order_v2"]
    act_type: ActType
    form_kind: Literal["order_form15"]
    form_number: Literal["15"]
    act_number: str | None = Field(description="Номер как на бланке, без добавления префикса из заявки")
    contract_number: str | None
    contract_date: str | None
    city: str | None
    date: str | None
    client: str | None
    object_number: str | None
    contact_phone: str | None
    address: str | None
    customer_person_name: str | None
    executor_org: str | None
    executor_person_name: str | None
    items: list[RecognizedItem] | None
    grand_total: float | None
    executor_name: str | None
    executor_signature_present: bool | None
    customer_name: str | None
    customer_signature_present: bool | None
    stamp_present: bool | None
    back: SkipValidation[BackData] | None
    field_issues: list[SkipValidation[RecognitionIssue]]
    image_quality_issues: list[SkipValidation[RecognitionIssue]]
    raw_values: dict[str, Any] = Field(default_factory=dict)


class WebhookEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event_id: UUID
    event_type: Literal["job.completed", "job.failed", "verification.completed"]
    request_id: Identifier
    status_url: str
    job_status: Literal["COMPLETED", "FAILED"]
    verification_status: VerificationStatus
    occurred_at: DateTimeString


ActResult.model_rebuild()
ActResponse.model_rebuild()

PageMeta = PageInput
PageResponse = PageOutput
ProcessActResponse = ActResponse
ReferenceItem = StroybatItem
StroybatReference = StroybatData
