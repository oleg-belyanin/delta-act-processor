import time

from fastapi import APIRouter, HTTPException, Request

from database import get_pool
from models import LoginRequest, LoginResponse
from utils.auth import create_token, verify_password

router = APIRouter()

# простая защита от перебора пароля: после 5 неудач — пауза 5 минут
_LOGIN_FAILS: dict[str, tuple[int, float]] = {}
_MAX_FAILS = 5
_BLOCK_SECONDS = 300


def _login_key(request: Request, username: str) -> str:
    ip = request.client.host if request.client else "?"
    return f"{ip}:{username}"


def _check_blocked(key: str) -> None:
    fails, blocked_until = _LOGIN_FAILS.get(key, (0, 0.0))
    if blocked_until > time.monotonic():
        raise HTTPException(status_code=429, detail="Слишком много попыток. Подождите несколько минут.")


def _record_fail(key: str) -> None:
    fails, _ = _LOGIN_FAILS.get(key, (0, 0.0))
    fails += 1
    blocked_until = time.monotonic() + _BLOCK_SECONDS if fails >= _MAX_FAILS else 0.0
    _LOGIN_FAILS[key] = (fails, blocked_until)


def _record_success(key: str) -> None:
    _LOGIN_FAILS.pop(key, None)


@router.post("/auth/login", response_model=LoginResponse)
async def login(body: LoginRequest, request: Request):
    request.state.audit_username = body.username  # журнал: кто пытался войти (пароль не пишется)
    key = _login_key(request, body.username)
    _check_blocked(key)

    pool = await get_pool()
    if pool is None:
        raise HTTPException(status_code=503, detail="База данных недоступна")

    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT username, password_hash, role FROM users WHERE username = $1",
            body.username,
        )

    if row is None or not verify_password(body.password, row["password_hash"]):
        _record_fail(key)
        raise HTTPException(status_code=401, detail="Неверный логин или пароль")

    _record_success(key)

    async with pool.acquire() as conn:
        await conn.execute("UPDATE users SET last_login = NOW() WHERE username = $1", body.username)

    token = create_token({"sub": row["username"], "role": row["role"]})

    return LoginResponse(
        token=token,
        role=row["role"],
        username=row["username"],
        must_change_password=row["username"] == "admin" and body.password == "admin",
    )
