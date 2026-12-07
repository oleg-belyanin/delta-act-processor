from fastapi import APIRouter, Depends, Query

from database import get_audit
from utils.auth import require_role

router = APIRouter()
_require_admin = Depends(require_role("admin"))


@router.get("/audit", dependencies=[_require_admin])
async def list_audit(
    page: int = Query(1, ge=1),
    limit: int = Query(50, ge=1, le=200),
    username: str | None = None,
    action: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
):
    return await get_audit(page=page, limit=limit, username=username, action=action,
                           date_from=date_from, date_to=date_to)
