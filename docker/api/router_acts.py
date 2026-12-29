import os
import json
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from database import complete_v2_review, get_acts, get_act_by_id, get_pool, get_v2_pages
from utils.auth import require_role

router = APIRouter()


class CorrectRequest(BaseModel):
    corrections: dict = Field(default_factory=dict)
    action: Literal["approve", "reject"] = "approve"

_require_staff = Depends(require_role("admin", "operator"))


@router.get("/acts", dependencies=[_require_staff])
async def list_acts(
    status: Optional[str] = Query(None),
    act_type: Optional[str] = Query(None),
    q: Optional[str] = Query(None),
    page: int = Query(1, ge=1),
    limit: int = Query(20, ge=1, le=100),
    created_from: Optional[str] = Query(None),
    created_to: Optional[str] = Query(None),
):
    return await get_acts(
        page=page,
        limit=limit,
        status=status if status else None,
        created_from=created_from or None,
        created_to=created_to or None,
        search=q if q else None,
        act_type=act_type if act_type else None,
    )


@router.get("/acts/images/{filename}", dependencies=[_require_staff])
async def get_act_image(filename: str):
    if os.path.basename(filename) != filename:
        raise HTTPException(status_code=400, detail="Некорректное имя файла")

    static_dir = os.getenv("STATIC_DIR", "/app/static/acts")
    path = os.path.abspath(os.path.join(static_dir, filename))
    root = os.path.abspath(static_dir)
    if not path.startswith(root + os.sep):
        raise HTTPException(status_code=400, detail="Некорректный путь")
    if not os.path.exists(path):
        raise HTTPException(status_code=404, detail="Фото не найдено")
    return FileResponse(path)


@router.get("/acts/{act_id}", dependencies=[_require_staff])
async def get_act(act_id: int):
    row = await get_act_by_id(act_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Акт не найден")

    prev_id, next_id = await _neighbors(act_id)
    pages = await get_v2_pages(row["request_id"])

    return {
        "id": row["id"],
        "pages": [{
            "number": page["page_number"],
            "side": page["side"],
            "sha256": page["sha256"],
            "status": page["status"],
            "image_url": _image_url(page["image_path"]),
        } for page in pages],
        "request_id": row["request_id"],
        "image_path": _image_url(row.get("image_path", "")),
        "act_type": row.get("act_type"),
        "act_number": row.get("act_number"),
        "status": row.get("status"),
        "recognized_data": row.get("recognized_data"),
        "stroybat_data": row.get("stroybat_data"),
        "validation_result": row.get("validation_result"),
        "operator_corrections": row.get("operator_corrections"),
        "rejection_reasons": row.get("rejection_reasons"),
        "error_code": row.get("error_code"),
        "error_detail": row.get("error_detail"),
        "confidence_score": row.get("confidence_score"),
        "engineer_id": row.get("engineer_id"),
        "created_at": row["created_at"].isoformat() if row.get("created_at") else None,
        "processed_at": row["processed_at"].isoformat() if row.get("processed_at") else None,
        "corrected_at": row["corrected_at"].isoformat() if row.get("corrected_at") else None,
        "prev_id": prev_id,
        "next_id": next_id,
    }


async def _neighbors(act_id: int) -> tuple[int | None, int | None]:
    """prev = более новый акт, next = более старый (по created_at)."""
    pool = await get_pool()
    if pool is None:
        return None, None
    async with pool.acquire() as conn:
        prev_row = await conn.fetchrow(
            "SELECT id FROM acts WHERE created_at > (SELECT created_at FROM acts WHERE id = $1) ORDER BY created_at ASC LIMIT 1",
            act_id,
        )
        next_row = await conn.fetchrow(
            "SELECT id FROM acts WHERE created_at < (SELECT created_at FROM acts WHERE id = $1) ORDER BY created_at DESC LIMIT 1",
            act_id,
        )
    return (prev_row["id"] if prev_row else None, next_row["id"] if next_row else None)


@router.post("/acts/{act_id}/correct", dependencies=[_require_staff])
async def correct_act(act_id: int, body: CorrectRequest):
    pool = await get_pool()
    if pool is None:
        raise HTTPException(status_code=503, detail="DB unavailable")

    new_status = "ACCEPTED" if body.action == "approve" else "REJECTED"

    async with pool.acquire() as conn:
        async with conn.transaction():
            existing = await conn.fetchrow("SELECT image_path FROM acts WHERE id = $1", act_id)
            if existing is None:
                raise HTTPException(status_code=404, detail="Акт не найден")

            row = await conn.fetchrow(
                """
                UPDATE acts
                SET status = $1,
                    operator_corrections = $2,
                    corrected_at = NOW()
                WHERE id = $3
                RETURNING id, status
                """,
                new_status,
                json.dumps(body.corrections, ensure_ascii=False),
                act_id,
            )

            # в обучающий датасет попадают только подтверждённые оператором акты, без дублей
            if body.action == "approve" and body.corrections:
                await conn.execute("DELETE FROM finetuning_dataset WHERE act_id = $1", act_id)
                await conn.execute(
                    """
                    INSERT INTO finetuning_dataset (act_id, image_path, corrected_data)
                    VALUES ($1, $2, $3)
                    """,
                    act_id,
                    existing["image_path"],
                    json.dumps(body.corrections, ensure_ascii=False),
                )

            review_result = await complete_v2_review(conn, act_id, new_status, body.corrections)
            if review_result is False:
                raise HTTPException(status_code=409, detail="Ручная проверка уже завершена")

    msg = "Акт исправлен и принят" if body.action == "approve" else "Акт отклонён"
    return {"status": row["status"], "message": msg}


def _image_url(path: str) -> str:
    if not path:
        return ""
    filename = os.path.basename(path)
    return f"/acts/images/{filename}"
