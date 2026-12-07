import logging
import os
import secrets
from datetime import datetime, timedelta, timezone

from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
import jwt
from passlib.context import CryptContext

logger = logging.getLogger("act_processor.auth")

APP_ENV = os.getenv("APP_ENV", "development").lower()
SECRET_KEY = os.getenv("JWT_SECRET_KEY", "").strip()
if not SECRET_KEY:
    if APP_ENV != "development":
        raise RuntimeError("JWT_SECRET_KEY is not set: generate it with scripts/generate_secrets.py and put it in .env")
    # только для разработки: ключ живёт до перезапуска api, после него выданные токены перестают действовать
    SECRET_KEY = secrets.token_urlsafe(32)
    logger.warning("JWT_SECRET_KEY is not set: using a temporary key (development only)")
ALGORITHM = "HS256"
EXPIRE_HOURS = 24

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")
bearer_scheme = HTTPBearer(auto_error=False)


def hash_password(password: str) -> str:
    return pwd_context.hash(password)


def verify_password(plain: str, hashed: str) -> bool:
    return pwd_context.verify(plain, hashed)


def create_token(data: dict) -> str:
    payload = data.copy()
    payload["exp"] = datetime.now(timezone.utc) + timedelta(hours=EXPIRE_HOURS)
    return jwt.encode(payload, SECRET_KEY, algorithm=ALGORITHM)


def decode_token(token: str) -> dict | None:
    try:
        return jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
    except jwt.PyJWTError:
        return None


async def get_current_user(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
) -> dict:
    if credentials is None:
        raise HTTPException(status_code=401, detail="Требуется авторизация")
    payload = decode_token(credentials.credentials)
    if payload is None:
        raise HTTPException(status_code=401, detail="Недействительный токен")
    username = payload.get("sub", "")
    token_role = payload.get("role", "")

    # токен сам по себе живёт 24ч — проверяем, что пользователь ещё существует
    # и роль не изменилась (иначе удалённый/пониженный пользователь ходит до истечения токена)
    from database import get_pool
    pool = await get_pool()
    if pool is not None:
        async with pool.acquire() as conn:
            row = await conn.fetchrow("SELECT role FROM users WHERE username = $1", username)
        if row is None:
            raise HTTPException(status_code=401, detail="Пользователь удалён")
        user = {"username": username, "role": row["role"]}
    else:
        # БД недоступна — полагаемся на токен (деградация, но не паралич системы)
        user = {"username": username, "role": token_role}
    request.state.user = user  # для журнала действий
    return user


def require_role(*roles: str):
    async def checker(user: dict = Depends(get_current_user)):
        if user["role"] not in roles:
            raise HTTPException(status_code=403, detail="Недостаточно прав")
        return user
    return checker
