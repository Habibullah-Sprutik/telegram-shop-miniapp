import hmac
import logging
from typing import Any

from fastapi import APIRouter, Header, HTTPException, status

from app.config import settings
from app.services.max_bot import handle_max_update

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/max", tags=["max-bot"])


@router.post("/webhook")
async def max_bot_webhook(
    payload: dict[str, Any],
    x_max_bot_api_secret: str | None = Header(default=None),
) -> dict[str, bool]:
    expected_secret = settings.get_max_webhook_secret()
    if not x_max_bot_api_secret or not hmac.compare_digest(x_max_bot_api_secret.strip(), expected_secret):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Недействительный секрет вебхука MAX",
        )

    try:
        await handle_max_update(payload)
    except Exception:
        logger.exception("Ошибка обработки входящего обновления MAX")
    return {"ok": True}
