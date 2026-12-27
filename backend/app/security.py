from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import json
import secrets
import time
from typing import Any
from urllib.parse import parse_qsl

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
import jwt

from app.config import settings

bearer_scheme = HTTPBearer(auto_error=False)


def verify_telegram_init_data(
    init_data: str,
    bot_token: str | None = None,
    max_age_seconds: int = 86400,
) -> dict[str, Any]:
    """
    Криптографическая проверка Telegram.WebApp.initData по алгоритму HMAC-SHA256.
    Возвращает распарсенный объект user и метаданные при успешной проверке.
    """
    token = (bot_token if bot_token is not None else settings.bot_token).strip()
    if not token:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Токен бота не настроен на сервере",
        )
    if not init_data or not init_data.strip():
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Отсутствует подпись Telegram WebApp",
        )

    pairs = dict(parse_qsl(init_data, keep_blank_values=True))
    received_hash = pairs.pop("hash", None)
    if not received_hash:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Некорректные данные авторизации Telegram",
        )

    data_check_string = "\n".join(f"{k}={v}" for k, v in sorted(pairs.items()))
    secret_key = hmac.new(b"WebAppData", token.encode("utf-8"), hashlib.sha256).digest()
    computed_hash = hmac.new(secret_key, data_check_string.encode("utf-8"), hashlib.sha256).hexdigest()

    if not hmac.compare_digest(computed_hash, received_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Подпись Telegram WebApp недействительна",
        )

    try:
        auth_date = int(pairs.get("auth_date", "0"))
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Некорректная метка времени авторизации",
        ) from exc

    now_ts = int(time.time())
    if auth_date <= 0 or (now_ts - auth_date) > max_age_seconds:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Сессия Telegram устарела, перезапустите магазин из бота",
        )

    raw_user = pairs.get("user")
    if not raw_user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Профиль пользователя Telegram не передан",
        )

    try:
        user_data = json.loads(raw_user)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Повреждённые данные профиля Telegram",
        ) from exc

    if not isinstance(user_data, dict) or "id" not in user_data:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Отсутствует Telegram ID пользователя",
        )

    return {
        "user": user_data,
        "auth_date": auth_date,
        "start_param": pairs.get("start_param"),
    }


def verify_max_init_data(
    init_data: str,
    max_bot_token: str | None = None,
    max_age_seconds: int = 86400,
) -> dict[str, Any]:
    """
    Криптографическая проверка MAX Bridge initData (window.WebApp.initData) по алгоритму HMAC-SHA256.
    Спецификация dev.max.ru: secret_key = HMAC-SHA256("WebAppData", MAX_BOT_TOKEN).
    """
    token = (max_bot_token if max_bot_token is not None else settings.max_bot_token).strip()
    if not token:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Токен бота MAX не настроен на сервере",
        )
    if not init_data or not init_data.strip():
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Отсутствует подпись MAX WebApp",
        )

    pairs = dict(parse_qsl(init_data, keep_blank_values=True))
    received_hash = pairs.pop("hash", None)
    if not received_hash:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Некорректные данные авторизации MAX",
        )

    data_check_string = "\n".join(f"{k}={v}" for k, v in sorted(pairs.items()))
    secret_key = hmac.new(b"WebAppData", token.encode("utf-8"), hashlib.sha256).digest()
    computed_hash = hmac.new(secret_key, data_check_string.encode("utf-8"), hashlib.sha256).hexdigest()

    if not hmac.compare_digest(computed_hash, received_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Подпись MAX WebApp недействительна",
        )

    try:
        auth_date = int(pairs.get("auth_date", "0"))
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Некорректная метка времени авторизации MAX",
        ) from exc

    now_ts = int(time.time())
    if auth_date <= 0 or (now_ts - auth_date) > max_age_seconds:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Сессия MAX устарела, перезапустите магазин из бота",
        )

    raw_user = pairs.get("user")
    if not raw_user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Профиль пользователя MAX не передан",
        )

    try:
        user_data = json.loads(raw_user)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Повреждённые данные профиля MAX",
        ) from exc

    uid = user_data.get("id") if isinstance(user_data, dict) else None
    if uid is None and isinstance(user_data, dict):
        uid = user_data.get("user_id")
    if not isinstance(user_data, dict) or uid is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Отсутствует ID пользователя MAX",
        )
    user_data["id"] = int(uid)

    return {
        "user": user_data,
        "auth_date": auth_date,
        "start_param": pairs.get("start_param"),
    }


def verify_admin_credentials(login: str, password: str) -> bool:
    # Сравниваем байты: compare_digest для str с кириллицей падает TypeError (500 вместо 401)
    login_ok = secrets.compare_digest(login.strip().encode("utf-8"), settings.admin_login.encode("utf-8"))
    pass_ok = secrets.compare_digest(password.encode("utf-8"), settings.admin_password.encode("utf-8"))
    return login_ok and pass_ok


def create_admin_jwt(subject: str) -> str:
    now = datetime.now(timezone.utc)
    payload = {
        "sub": subject,
        "role": "admin",
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(hours=settings.jwt_expire_hours)).timestamp()),
    }
    return jwt.encode(payload, settings.jwt_secret_key, algorithm="HS256")


def require_admin(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
) -> dict[str, Any]:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Требуется авторизация администратора",
        )
    try:
        payload = jwt.decode(
            credentials.credentials,
            settings.jwt_secret_key,
            algorithms=["HS256"],
            options={"require": ["exp", "sub"]},
        )
    except jwt.PyJWTError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Недействительный или истёкший токен администратора",
        ) from exc

    if payload.get("role") != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Недостаточно прав",
        )
    return payload
