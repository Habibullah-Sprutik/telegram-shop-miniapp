from datetime import datetime, timedelta, timezone
import html
import ipaddress
import secrets
import time
from typing import Any

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from fastapi import APIRouter, Depends, HTTPException, Query, Request, status

from app.bot.runner import alert_admins
from app.config import settings
from app.schemas import (
    AdminLoginRequest,
    AdminMagicLinkAuthRequest,
    AdminTelegramAuthRequest,
    AdminTokenResponse,
    AdminVerify2FARequest,
)
from app.security import (
    create_admin_jwt,
    require_admin,
    verify_admin_credentials,
    verify_telegram_init_data,
)

router = APIRouter(prefix="/api/admin/auth", tags=["admin-auth"])

_LOGIN_FAILURES: dict[str, list[float]] = {}
MAX_FAILED_ATTEMPTS = 5
LOCKOUT_WINDOW_SECONDS = 600

# Одноразовые коды 2FA через Telegram: challenge_id -> {code, login, expires_at, attempts}
_PENDING_2FA: dict[str, dict[str, Any]] = {}
# Одноразовые быстрые ссылки для ПК из команды /admin в боте: token -> (tg_id, expires_at)
_MAGIC_LINKS: dict[str, tuple[int, float]] = {}
OTP_TTL_SECONDS = 300


def _cleanup_expired_tokens() -> None:
    now = time.monotonic()
    for cid in [k for k, v in _PENDING_2FA.items() if now > float(v["expires_at"])]:
        _PENDING_2FA.pop(cid, None)
    for tok in [k for k, (_, exp) in _MAGIC_LINKS.items() if now > exp]:
        _MAGIC_LINKS.pop(tok, None)
    if len(_LOGIN_FAILURES) > 200:
        for ip_key in list(_LOGIN_FAILURES.keys()):
            fresh = [ts for ts in _LOGIN_FAILURES.get(ip_key, []) if (now - ts) < LOCKOUT_WINDOW_SECONDS]
            if fresh:
                _LOGIN_FAILURES[ip_key] = fresh
            else:
                _LOGIN_FAILURES.pop(ip_key, None)


def _extract_client_ip(request: Request) -> str:
    """
    Определяет реальный IP клиента. Если запрос пришёл через локальный reverse-proxy Caddy
    внутри Docker-сети (loopback/private IP), берёт крайний адрес из X-Forwarded-For,
    чтобы чужие попытки подбора пароля не заблокировали вход самому владельцу магазина.
    """
    peer_host = request.client.host if request.client else ""
    try:
        ip_obj = ipaddress.ip_address(peer_host)
        is_trusted_proxy = ip_obj.is_loopback or ip_obj.is_private
    except ValueError:
        is_trusted_proxy = False

    if is_trusted_proxy:
        xff = (request.headers.get("x-forwarded-for") or "").strip()
        if xff:
            first_ip = xff.split(",")[0].strip()
            if first_ip:
                return first_ip[:64]
        xri = (request.headers.get("x-real-ip") or "").strip()
        if xri:
            return xri[:64]

    return peer_host or "unknown"


def create_admin_magic_token(tg_id: int) -> str:
    """Создаёт одноразовый криптостойкий токен (живёт 5 минут) для входа владельца с браузера ПК из бота."""
    _cleanup_expired_tokens()
    token = secrets.token_urlsafe(32)
    _MAGIC_LINKS[token] = (tg_id, time.monotonic() + OTP_TTL_SECONDS)
    return token


def _check_rate_limit(client_ip: str) -> None:
    now = time.monotonic()
    recent = [ts for ts in _LOGIN_FAILURES.get(client_ip, []) if (now - ts) < LOCKOUT_WINDOW_SECONDS]
    _LOGIN_FAILURES[client_ip] = recent
    if len(recent) >= MAX_FAILED_ATTEMPTS:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Слишком много неверных попыток входа. Подождите 10 минут.",
        )


def _record_failure(client_ip: str) -> None:
    now = time.monotonic()
    _LOGIN_FAILURES.setdefault(client_ip, []).append(now)


def _describe_user_agent(ua_raw: str) -> str:
    """Человекочитаемое определение ОС и браузера по User-Agent для уведомления безопасности в Telegram."""
    ua = (ua_raw or "").strip()
    if not ua:
        return "Неизвестное устройство"

    if "iPhone" in ua:
        os_name = "iPhone (iOS)"
    elif "iPad" in ua:
        os_name = "iPad"
    elif "Android" in ua:
        os_name = "Android"
    elif "Macintosh" in ua or "Mac OS X" in ua:
        os_name = "Mac (macOS)"
    elif "Windows" in ua:
        os_name = "ПК (Windows)"
    elif "Linux" in ua:
        os_name = "ПК (Linux)"
    else:
        os_name = "Устройство"

    if "YaBrowser/" in ua:
        browser = "Яндекс Браузер"
    elif "Edg/" in ua:
        browser = "Edge"
    elif "OPR/" in ua or "Opera" in ua:
        browser = "Opera"
    elif "Firefox/" in ua:
        browser = "Firefox"
    elif "Chrome/" in ua and "Chromium" not in ua:
        browser = "Chrome"
    elif "Safari/" in ua:
        browser = "Safari"
    else:
        browser = "браузер"

    return f"{os_name} · {browser}"


def resolve_2fa_button_decision(
    short_id: str,
    *,
    approve: bool,
    admin_tg_id: int,
) -> tuple[str, dict[str, Any] | None]:
    """Обрабатывает нажатие кнопки «Да, это я» или «Нет, заблокировать» в Telegram-боте владельца."""
    _cleanup_expired_tokens()
    matched_state: dict[str, Any] | None = None
    for st in _PENDING_2FA.values():
        if st.get("short_id") == short_id:
            matched_state = st
            break

    if matched_state is None:
        return ("expired", None)

    cur_decision = str(matched_state.get("decision", "pending"))
    if cur_decision != "pending":
        return (cur_decision, matched_state)

    if approve:
        matched_state["decision"] = "approved"
        matched_state["approved_by_tg_id"] = admin_tg_id
        return ("approved", matched_state)

    matched_state["decision"] = "rejected"
    bad_ip = str(matched_state.get("client_ip") or "")
    if bad_ip:
        for _ in range(MAX_FAILED_ATTEMPTS):
            _record_failure(bad_ip)
    return ("rejected", matched_state)


def clear_login_rate_limits() -> None:
    _LOGIN_FAILURES.clear()
    _PENDING_2FA.clear()
    _MAGIC_LINKS.clear()


@router.post("/login", response_model=AdminTokenResponse)
async def admin_login_password(payload: AdminLoginRequest, request: Request) -> AdminTokenResponse:
    client_ip = _extract_client_ip(request)
    _check_rate_limit(client_ip)
    _cleanup_expired_tokens()

    if not verify_admin_credentials(payload.login, payload.password):
        _record_failure(client_ip)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Неверный логин или пароль администратора",
        )

    _LOGIN_FAILURES.pop(client_ip, None)

    # Двухфакторная защита через Telegram: кнопки «Да, это я / Нет, заблокировать» + IP + устройство + резервный код
    if settings.admin_require_tg_2fa and settings.admin_tg_ids:
        code = f"{secrets.randbelow(900000) + 100000}"
        challenge_id = secrets.token_urlsafe(24)
        short_id = secrets.token_hex(8)
        device_label = _describe_user_agent(request.headers.get("user-agent", ""))
        msk_now = datetime.now(timezone(timedelta(hours=3))).strftime("%d.%m.%Y %H:%M МСК")

        _PENDING_2FA[challenge_id] = {
            "code": code,
            "short_id": short_id,
            "login": payload.login.strip(),
            "client_ip": client_ip,
            "device": device_label,
            "time_msk": msk_now,
            "decision": "pending",
            "expires_at": time.monotonic() + OTP_TTL_SECONDS,
            "attempts": 0,
        }
        kb = InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text="Да, это я (разрешить вход)", callback_data=f"auth2fa:yes:{short_id}")],
                [InlineKeyboardButton(text="Нет, заблокировать!", callback_data=f"auth2fa:no:{short_id}")],
            ]
        )
        await alert_admins(
            "<b>Запрос на вход в Веб-админку OREXA</b>\n\n"
            f"<b>Логин:</b> <code>{html.escape(payload.login.strip())}</code>\n"
            f"<b>Устройство:</b> {html.escape(device_label)}\n"
            f"<b>IP-адрес:</b> <code>{html.escape(client_ip)}</code>\n"
            f"<b>Время:</b> {html.escape(msk_now)}\n\n"
            "<b>Это вы входите в панель?</b>\n"
            "Нажмите «Да, это я», и админка сразу откроется в браузере.\n"
            f"<i>Одноразовый код: <code>{code}</code> (действует 5 минут)</i>",
            reply_markup=kb,
        )
        return AdminTokenResponse(requires_2fa=True, challenge_id=challenge_id)

    token = create_admin_jwt(subject=f"login:{payload.login.strip()}")
    return AdminTokenResponse(access_token=token)


@router.get("/poll-2fa")
async def admin_poll_2fa(
    request: Request,
    challenge_id: str = Query(..., min_length=8, max_length=128),
) -> dict[str, str]:
    client_ip = _extract_client_ip(request)
    _cleanup_expired_tokens()

    state = _PENDING_2FA.get(challenge_id)
    if state is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Время ожидания подтверждения истекло. Введите логин и пароль заново.",
        )

    decision = str(state.get("decision", "pending"))
    if decision == "rejected":
        _PENDING_2FA.pop(challenge_id, None)
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Вход отклонён владельцем в Telegram. Доступ с этого IP временно ограничен.",
        )

    if decision == "approved":
        _PENDING_2FA.pop(challenge_id, None)
        _LOGIN_FAILURES.pop(client_ip, None)
        token = create_admin_jwt(subject=f"login_2fa:{state['login']}")
        return {"status": "approved", "access_token": token}

    return {"status": "pending", "access_token": ""}


@router.post("/verify-2fa", response_model=AdminTokenResponse)
async def admin_verify_2fa(payload: AdminVerify2FARequest, request: Request) -> AdminTokenResponse:
    client_ip = _extract_client_ip(request)
    _check_rate_limit(client_ip)
    _cleanup_expired_tokens()

    state = _PENDING_2FA.get(payload.challenge_id)
    if state is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Код подтверждения истёк. Введите логин и пароль заново.",
        )
    if state.get("decision") == "rejected":
        _PENDING_2FA.pop(payload.challenge_id, None)
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Вход отклонён владельцем в Telegram.",
        )

    clean_code = "".join(ch for ch in payload.code if ch.isdigit())
    expected_code = str(state["code"])
    if not secrets.compare_digest(clean_code.encode("utf-8"), expected_code.encode("utf-8")):
        state["attempts"] = int(state["attempts"]) + 1
        _record_failure(client_ip)
        if int(state["attempts"]) >= 5:
            _PENDING_2FA.pop(payload.challenge_id, None)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Неверный код из Telegram",
        )

    _PENDING_2FA.pop(payload.challenge_id, None)
    _LOGIN_FAILURES.pop(client_ip, None)
    token = create_admin_jwt(subject=f"login_2fa:{state['login']}")
    return AdminTokenResponse(access_token=token)


@router.post("/magic", response_model=AdminTokenResponse)
async def admin_login_magic_link(payload: AdminMagicLinkAuthRequest, request: Request) -> AdminTokenResponse:
    client_ip = _extract_client_ip(request)
    _check_rate_limit(client_ip)
    _cleanup_expired_tokens()

    entry = _MAGIC_LINKS.pop(payload.magic_token.strip(), None)
    if entry is None:
        _record_failure(client_ip)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Одноразовая ссылка устарела или уже была использована. Запросите новую через /admin в боте.",
        )

    tg_id, expires_at = entry
    if time.monotonic() > expires_at or tg_id not in settings.admin_tg_ids:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Недостаточно прав",
        )

    _LOGIN_FAILURES.pop(client_ip, None)
    token = create_admin_jwt(subject=f"tg_magic:{tg_id}")
    return AdminTokenResponse(access_token=token)


@router.post("/telegram", response_model=AdminTokenResponse)
async def admin_login_telegram(payload: AdminTelegramAuthRequest) -> AdminTokenResponse:
    verified = verify_telegram_init_data(payload.init_data)
    tg_id = int(verified["user"]["id"])
    if tg_id not in settings.admin_tg_ids:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Этот аккаунт Telegram не является администратором магазина",
        )
    token = create_admin_jwt(subject=f"tg:{tg_id}")
    return AdminTokenResponse(access_token=token)


@router.get("/me")
async def admin_me(admin_payload: dict[str, Any] = Depends(require_admin)) -> dict[str, Any]:
    return {"ok": True, "sub": admin_payload.get("sub"), "role": admin_payload.get("role")}
