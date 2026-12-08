"""Журнал действий пользователей.

Пишется запись на каждый запрос, который меняет данные, читает персональные данные (акты, фото, выгрузки, разметка,
пользователи, сам журнал) или отклонён из-за авторизации. Тела запросов не пишутся никогда: в них пароли и ПДн.
Запись идёт в таблицу audit_log и отдельной JSON-строкой в логгер «audit» (stdout контейнера, для сбора в SIEM).
"""
import json
import logging
from typing import Any

logger = logging.getLogger("audit")

# GET-запросы к этим префиксам возвращают персональные данные и поэтому попадают в журнал
_PII_PREFIXES = ("/acts", "/analytics", "/labels", "/finetuning/dataset", "/users", "/audit", "/v2/process-act")
_SKIP_PATHS = {"/health"}
_QUERY_LIMIT = 200


def should_audit(method: str, path: str, status_code: int) -> bool:
    if path in _SKIP_PATHS:
        return False
    if status_code in (401, 403):
        return True
    if method not in ("GET", "HEAD", "OPTIONS"):
        return True
    return method == "GET" and path.startswith(_PII_PREFIXES)


def build_entry(method: str, path: str, route_path: str | None, path_params: dict | None, query: dict,
                status_code: int, user: dict | None, ip: str | None, extra_username: str | None = None) -> dict:
    username = (user or {}).get("username") or extra_username
    role = (user or {}).get("role")
    if path == "/process-act" or path.startswith("/v2/process-act"):
        username, role = username or "api-key", role or "api-key"
    object_id = ",".join(str(v) for v in (path_params or {}).values()) or None
    details: dict[str, Any] = {}
    if query:
        details["query"] = {k: str(v)[:_QUERY_LIMIT] for k, v in query.items()}
    return {
        "username": username, "role": role, "ip": ip, "method": method,
        "action": route_path or path, "object_id": object_id[:200] if object_id else None,
        "status_code": status_code, "success": status_code < 400, "details": details or None,
    }


async def write(entry: dict) -> None:
    from database import insert_audit
    logger.info(json.dumps(entry, ensure_ascii=False, default=str))
    try:
        await insert_audit(entry)
    except Exception as exc:  # журнал не должен ронять запрос
        logger.warning("Не удалось записать в журнал: %s", exc)
