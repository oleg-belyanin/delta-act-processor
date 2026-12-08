from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class PageMeta(BaseModel):
    model_config = ConfigDict(extra="forbid")

    file_key: str = Field(min_length=1, max_length=100, pattern=r"^[A-Za-z0-9._-]+$")
    number: int = Field(ge=1)
    side: Literal["front", "back", "continuation"]
    required: bool | None = None


class ApiError(BaseModel):
    code: str
    message: str
    retryable: bool = False
    page_number: int | None = None
    side: str | None = None


class PageResponse(BaseModel):
    number: int
    side: str
    file_key: str
    sha256: str
    status: str


class ActResult(BaseModel):
    message: str | None = None
    confidence: float | None = None
    recognized_data: dict[str, Any] | None = None
    issues: list[dict[str, Any]] = Field(default_factory=list)
    comparison_issues: list[dict[str, Any]] = Field(default_factory=list)
    validation_warnings: list[str] = Field(default_factory=list)
    rejection_reasons: list[str] = Field(default_factory=list)
    validated_at: str | None = None
    reviewed_at: str | None = None
    review_status: str | None = None


class ProcessActResponse(BaseModel):
    contract_version: Literal["2.0"] = "2.0"
    request_id: str | None
    job_status: Literal["QUEUED", "PROCESSING", "COMPLETED", "FAILED"] | None
    verification_status: Literal["ACCEPTED", "PENDING_REVIEW", "REJECTED"] | None
    document_hash: str | None = None
    status_url: str | None = None
    created_at: str | None = None
    started_at: str | None = None
    completed_at: str | None = None
    expires_at: str | None = None
    pages: list[PageResponse] = Field(default_factory=list)
    result: ActResult | None = None
    error: ApiError | None = None


class ReferenceItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str | None = None
    name: str | None = None
    quantity: float | None = None
    price: float | None = None
    total: float | None = None


class StroybatReference(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    schema_version: Literal["stroybat_reference_v1"] = Field(alias="schema")
    act_number: str | None = None
    date: str | None = None
    client: str | None = None
    object_number: str | None = None
    address: str | None = None
    executor_name: str | None = None
    grand_total: float | None = None
    items: list[ReferenceItem] | None = None
