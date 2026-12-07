from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from database import get_pool
from utils.auth import hash_password, require_role

router = APIRouter()
_require_admin = Depends(require_role("admin"))

ROLES = ("admin", "operator", "manager")


class UserCreate(BaseModel):
    username: str = Field(min_length=2, max_length=100)
    password: str = Field(min_length=8)
    role: str = "operator"


class PasswordChange(BaseModel):
    password: str = Field(min_length=8)


@router.get("/users", dependencies=[_require_admin])
async def list_users():
    pool = await get_pool()
    if pool is None:
        raise HTTPException(status_code=503, detail="База данных недоступна")
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            "SELECT username, role, created_at, last_login FROM users ORDER BY username"
        )
    return {
        "items": [
            {
                "username": r["username"],
                "role": r["role"],
                "created_at": r["created_at"].isoformat() if r["created_at"] else None,
                "last_login": r["last_login"].isoformat() if r["last_login"] else None,
            }
            for r in rows
        ]
    }


@router.post("/users", dependencies=[_require_admin])
async def create_user(body: UserCreate):
    if body.role not in ROLES:
        raise HTTPException(status_code=400, detail=f"Роль должна быть одной из: {', '.join(ROLES)}")
    pool = await get_pool()
    if pool is None:
        raise HTTPException(status_code=503, detail="База данных недоступна")
    async with pool.acquire() as conn:
        existing = await conn.fetchrow("SELECT username FROM users WHERE username = $1", body.username)
        if existing:
            raise HTTPException(status_code=409, detail="Пользователь уже существует")
        await conn.execute(
            "INSERT INTO users (username, password_hash, role) VALUES ($1, $2, $3)",
            body.username,
            hash_password(body.password),
            body.role,
        )
    return {"status": "OK", "message": f"Пользователь {body.username} создан"}


@router.put("/users/{username}/password", dependencies=[_require_admin])
async def change_password(username: str, body: PasswordChange):
    pool = await get_pool()
    if pool is None:
        raise HTTPException(status_code=503, detail="База данных недоступна")
    async with pool.acquire() as conn:
        result = await conn.execute(
            "UPDATE users SET password_hash = $1 WHERE username = $2",
            hash_password(body.password),
            username,
        )
    if result == "UPDATE 0":
        raise HTTPException(status_code=404, detail="Пользователь не найден")
    return {"status": "OK", "message": f"Пароль пользователя {username} изменён"}


@router.delete("/users/{username}", dependencies=[_require_admin])
async def delete_user(username: str, user: dict = _require_admin):
    if username == user["username"]:
        raise HTTPException(status_code=400, detail="Нельзя удалить самого себя")
    pool = await get_pool()
    if pool is None:
        raise HTTPException(status_code=503, detail="База данных недоступна")
    async with pool.acquire() as conn:
        result = await conn.execute("DELETE FROM users WHERE username = $1", username)
    if result == "DELETE 0":
        raise HTTPException(status_code=404, detail="Пользователь не найден")
    return {"status": "OK", "message": f"Пользователь {username} удалён"}