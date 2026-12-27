from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.database import get_db
from app.models import ShopSettings
from app.schemas import PublicSettingsOut

router = APIRouter(prefix="/api/settings", tags=["settings"])


async def get_or_create_shop_settings(db: AsyncSession) -> ShopSettings:
    row = await db.get(ShopSettings, 1)
    if row is None:
        row = ShopSettings(id=1)
        db.add(row)
        await db.commit()
        await db.refresh(row)
    return row


def _public_reviews_channel_url(raw_channel: str) -> str:
    val = (raw_channel or "").strip()
    if not val:
        return ""
    if val.startswith("https://t.me/"):
        return val
    if val.startswith("@") and len(val) > 1:
        return f"https://t.me/{val[1:]}"
    return ""


@router.get("/public", response_model=PublicSettingsOut)
async def get_public_settings(db: AsyncSession = Depends(get_db)) -> PublicSettingsOut:
    row = await get_or_create_shop_settings(db)
    return PublicSettingsOut(
        jar_500g_price_rub=row.jar_500g_price_rub,
        jar_1kg_price_rub=row.jar_1kg_price_rub,
        yanino_free_delivery_from_rub=row.yanino_free_delivery_from_rub,
        yanino_delivery_fee_rub=row.yanino_delivery_fee_rub,
        yanino_min_order_rub=row.yanino_min_order_rub,
        pickup_enabled=row.pickup_enabled,
        pickup_address=row.pickup_address,
        ozon_url=row.ozon_url,
        wb_url=row.wb_url,
        charity_percent=row.charity_percent,
        bonus_cashback_percent=row.bonus_cashback_percent,
        max_bonus_pay_percent=row.max_bonus_pay_percent,
        referral_inviter_bonus_rub=row.referral_inviter_bonus_rub,
        referral_friend_bonus_rub=row.referral_friend_bonus_rub,
        support_tg_username=row.support_tg_username.lstrip("@"),
        bot_username=settings.bot_username.lstrip("@") or "orexa_shop_bot",
        max_bot_username=(settings.max_bot_username or "orexa_max_bot").lstrip("@"),
        reviews_channel_url=_public_reviews_channel_url(row.reviews_channel_id),
        tg_channel_url=row.tg_channel_url or "",
        max_channel_url=row.max_channel_url or "",
        max_bot_url=row.max_bot_url or "",
        seller_legal_name=row.seller_legal_name or "",
        seller_inn=row.seller_inn or "",
        seller_ogrnip=row.seller_ogrnip or "",
    )
