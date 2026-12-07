from __future__ import annotations

from typing import Any, Optional

from pydantic import BaseModel, Field

from services.form_schema import SCHEMA_VERSION


# ── Recognized data ─────────────────────────────────────────────────

class RecognizedData(BaseModel):
    schema_version: str = SCHEMA_VERSION
    act_type: Optional[str] = None
    form_kind: Optional[str] = None
    form_number: Optional[str] = None
    act_number: Optional[str] = None
    contract_number: Optional[str] = None
    contract_date: Optional[str] = None
    city: Optional[str] = None
    date: Optional[str] = None
    client: Optional[str] = None
    object_number: Optional[str] = None
    contact_phone: Optional[str] = None
    address: Optional[str] = None
    customer_person_name: Optional[str] = None
    executor_org: Optional[str] = None
    executor_person_name: Optional[str] = None
    # поля Формы-13 (выведена из работы): оставлены пустыми, чтобы разбор ответа у Стройбата и история в БД не ломались
    customer_person_position: Optional[str] = None
    system_details: list[str] = Field(default_factory=list)
    system_details_other: Optional[str] = None
    work_category: list[str] = Field(default_factory=list)
    work_category_other: Optional[str] = None
    items: list[dict[str, Any]] = Field(default_factory=list)
    grand_total: Optional[float] = None
    completed_works: Optional[str] = None
    executor_name: Optional[str] = None
    executor_signature_present: Optional[bool] = None
    customer_name: Optional[str] = None
    customer_signature_present: Optional[bool] = None
    stamp_present: Optional[bool] = None
    stamp_absent_note_present: Optional[bool] = None
    field_issues: list[dict[str, Any]] = Field(default_factory=list)
    raw_values: Optional[dict[str, Any]] = None  # исходные прочтения полей, которые изменила постобработка
    work_description: Optional[str] = None
    work_volume: Optional[float] = None


# ── API → Stroybat ──────────────────────────────────────────────────

class StroybatResponse(BaseModel):
    request_id: str
    status: str  # ACCEPTED | PENDING_REVIEW | REJECTED | ERROR
    message: str
    confidence: Optional[float] = None
    recognized_data: Optional[RecognizedData] = None
    validation_warnings: list[str] = Field(default_factory=list)
    rejection_reasons: list[str] = Field(default_factory=list)
    issues: list[dict[str, Any]] = Field(default_factory=list)
    comparison_issues: list[dict[str, Any]] = Field(default_factory=list)
    error_code: Optional[str] = None
    error_detail: Optional[str] = None
    validated_at: Optional[str] = None


# ── Auth ────────────────────────────────────────────────────────────

class LoginRequest(BaseModel):
    username: str
    password: str


class LoginResponse(BaseModel):
    token: str
    role: str
    username: str
    must_change_password: bool = False
