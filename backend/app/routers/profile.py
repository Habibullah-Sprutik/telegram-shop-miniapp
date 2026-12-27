from datetime import datetime, timezone
import html
import json
import logging
import re

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.bot.messages import build_storefront_button
from app.bot.runner import get_bot
from app.config import settings
from app.database import get_db
from app.models import BonusLedger, Category, Order, Product, Review, SavedAddress, User
from app.routers.catalog import _to_list_item
from app.routers.orders import _order_to_out, resolve_buyer_user
from app.routers.settings import get_or_create_shop_settings
from app.schemas import (
    BonusLedgerItemOut,
    BuyerProfileOut,
    CreateReviewRequest,
    OrderOut,
    PackagingType,
    RepeatOrderItemOut,
    RepeatOrderResponse,
    SavedAddressCreateRequest,
    SavedAddressOut,
    SyncSavedCartRequest,
    UpdateOrderContactRequest,
    UserReviewSummaryOut,
)
from app.services.image_upload import save_validated_image
from app.services.order_service import cancel_order, update_order_buyer_contacts, validate_and_normalize_yanino_address

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/profile", tags=["profile"])


def _require_buyer(user: User | None = Depends(resolve_buyer_user)) -> User:
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Требуется вход через Telegram",
        )
    return user


@router.get("", response_model=BuyerProfileOut)
async def get_buyer_profile(
    db: AsyncSession = Depends(get_db),
    user: User = Depends(_require_buyer),
) -> BuyerProfileOut:
    shop_cfg = await get_or_create_shop_settings(db)

    addresses = (
        await db.scalars(
            select(SavedAddress)
            .where(SavedAddress.user_id == user.id)
            .order_by(SavedAddress.is_default.desc(), SavedAddress.id.desc())
        )
    ).all()

    ledger_rows = (
        await db.scalars(
            select(BonusLedger)
            .where(BonusLedger.user_id == user.id)
            .order_by(BonusLedger.created_at.desc())
            .limit(30)
        )
    ).all()

    orders = (
        await db.scalars(
            select(Order)
            .options(selectinload(Order.items))
            .where(Order.user_id == user.id)
            .order_by(Order.created_at.desc())
            .limit(50)
        )
    ).all()

    reviews = (
        await db.scalars(
            select(Review)
            .options(selectinload(Review.product))
            .where(Review.user_id == user.id)
            .order_by(Review.created_at.desc())
            .limit(50)
        )
    ).all()

    if getattr(user, "platform", "telegram") == "max" and getattr(user, "max_user_id", None):
        max_bot = (settings.max_bot_username or "orexa_max_bot").lstrip("@").strip()
        ref_link = f"https://max.ru/{max_bot}?start=ref_max_{user.max_user_id}"
    else:
        bot_username = settings.bot_username.lstrip("@").strip() or "orexa_shop_bot"
        ref_link = f"https://t.me/{bot_username}?start=ref_{user.tg_id}"

    return BuyerProfileOut(
        tg_id=user.max_user_id if (user.platform == "max" and user.max_user_id) else user.tg_id,
        platform=user.platform or "telegram",
        first_name=user.first_name,
        username=user.username,
        phone=user.phone,
        bonus_balance_rub=user.bonus_balance_rub,
        charity_total_rub=user.charity_total_rub,
        referral_link=ref_link,
        referral_inviter_bonus_rub=shop_cfg.referral_inviter_bonus_rub,
        referral_friend_bonus_rub=shop_cfg.referral_friend_bonus_rub,
        bonus_cashback_percent=shop_cfg.bonus_cashback_percent,
        addresses=[SavedAddressOut.model_validate(a) for a in addresses],
        bonus_history=[
            BonusLedgerItemOut(
                id=b.id,
                amount_rub=b.amount_rub,
                reason=b.reason,
                created_at=b.created_at,
            )
            for b in ledger_rows
        ],
        orders=[_order_to_out(o) for o in orders],
        my_reviews=[
            UserReviewSummaryOut(
                id=r.id,
                order_id=r.order_id,
                product_id=r.product_id,
                product_name=r.product.name if r.product else "Товар",
                rating=r.rating,
                text=r.text,
                photo_url=r.photo_urls[0] if r.photo_urls else r.photo_url,
                photo_urls=r.photo_urls,
                status=r.status,
                created_at=r.created_at,
            )
            for r in reviews
        ],
    )


@router.put("/cart")
async def sync_buyer_saved_cart(
    payload: SyncSavedCartRequest,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(_require_buyer),
) -> dict[str, int | bool]:
    """Автоматическая синхронизация корзины покупателя для сохранения между сессиями и аналитики в админке."""
    now = datetime.now(timezone.utc)
    compact = [
        {
            "product_id": int(it.product_id),
            "quantity": int(it.quantity),
            "packaging_type": it.packaging_type,
        }
        for it in payload.items[:100]
    ]
    user.saved_cart_json = json.dumps(compact, ensure_ascii=False)
    user.saved_cart_updated_at = now if compact else None
    user.last_seen_at = now
    await db.commit()
    return {"ok": True, "items_count": len(compact)}


@router.post("/addresses", response_model=SavedAddressOut, status_code=status.HTTP_201_CREATED)
async def add_saved_address(
    payload: SavedAddressCreateRequest,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(_require_buyer),
) -> SavedAddressOut:
    line = validate_and_normalize_yanino_address(payload.address_line)
    if payload.is_default:
        existing = (
            await db.scalars(select(SavedAddress).where(SavedAddress.user_id == user.id))
        ).all()
        for row in existing:
            row.is_default = False

    addr = SavedAddress(
        user_id=user.id,
        address_line=line,
        comment=payload.comment.strip(),
        is_default=payload.is_default,
    )
    db.add(addr)
    await db.commit()
    await db.refresh(addr)
    return SavedAddressOut.model_validate(addr)


@router.delete("/addresses/{address_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_saved_address(
    address_id: int,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(_require_buyer),
) -> None:
    addr = await db.scalar(
        select(SavedAddress).where(SavedAddress.id == address_id, SavedAddress.user_id == user.id)
    )
    if addr is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Адрес не найден")
    await db.delete(addr)
    await db.commit()


@router.post("/orders/{order_number}/repeat", response_model=RepeatOrderResponse)
async def repeat_past_order(
    order_number: str,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(_require_buyer),
) -> RepeatOrderResponse:
    order = await db.scalar(
        select(Order)
        .options(selectinload(Order.items))
        .where(Order.order_number == order_number, Order.user_id == user.id)
    )
    if order is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Заказ не найден")

    added: list[RepeatOrderItemOut] = []
    unavailable: list[str] = []

    for it in order.items:
        if it.product_id is None:
            unavailable.append(it.product_name_snapshot)
            continue

        product = await db.scalar(
            select(Product)
            .join(Category, Product.category_id == Category.id)
            .options(selectinload(Product.category))
            .where(Product.id == it.product_id, Product.is_active.is_(True), Category.is_active.is_(True))
        )
        if product is None or not product.in_stock:
            unavailable.append(it.product_name_snapshot)
            continue

        if product.unit_type == "weight":
            available_rounded = (product.stock_quantity // 100) * 100
            qty = min(it.quantity, available_rounded)
            if qty < 100:
                unavailable.append(product.name)
                continue
        else:
            qty = min(it.quantity, product.stock_quantity)
            if qty < 1:
                unavailable.append(product.name)
                continue

        pkg: PackagingType = "bag"
        if it.packaging_type in ("jar_500g", "jar_1kg") and product.allow_jar_packaging:
            pkg = it.packaging_type  # type: ignore[assignment]

        added.append(
            RepeatOrderItemOut(
                product=_to_list_item(product),
                quantity=qty,
                packaging_type=pkg,
            )
        )

    return RepeatOrderResponse(added_items=added, unavailable_names=unavailable)


@router.post("/orders/{order_number}/cancel", response_model=OrderOut)
async def buyer_cancel_unpaid_order(
    order_number: str,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(_require_buyer),
) -> OrderOut:
    order = await db.scalar(
        select(Order).where(Order.order_number == order_number, Order.user_id == user.id)
    )
    if order is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Заказ не найден")
    if order.payment_status == "paid":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Оплаченный заказ отменяется через поддержку магазина",
        )
    cancelled = await cancel_order(db=db, order_number=order_number, notify=False)
    return _order_to_out(cancelled)


@router.patch("/orders/{order_number}/contact", response_model=OrderOut)
async def buyer_update_order_contact(
    order_number: str,
    payload: UpdateOrderContactRequest,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(_require_buyer),
) -> OrderOut:
    updated = await update_order_buyer_contacts(
        db=db,
        order_number=order_number,
        user=user,
        payload=payload,
    )
    return _order_to_out(updated)


@router.post("/reviews/upload-photo")
async def upload_review_photo(
    file: UploadFile = File(...),
    _user: User = Depends(_require_buyer),
) -> dict[str, str]:
    photo_url = await save_validated_image(file, subdir="reviews")
    return {"photo_url": photo_url}


@router.post("/reviews", response_model=UserReviewSummaryOut, status_code=status.HTTP_201_CREATED)
async def submit_buyer_review(
    payload: CreateReviewRequest,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(_require_buyer),
) -> UserReviewSummaryOut:
    order = await db.scalar(
        select(Order)
        .options(selectinload(Order.items))
        .where(Order.id == payload.order_id, Order.user_id == user.id)
    )
    if order is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Заказ не найден")

    # Отзыв разрешён только на оплаченный и доставленный заказ (или оплаченный завершённый)
    if order.payment_status != "paid" or order.order_status != "completed":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Оставить отзыв можно после получения оплаченного заказа",
        )

    purchased_product_ids = {it.product_id for it in order.items if it.product_id is not None}
    if payload.product_id not in purchased_product_ids:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Этот товар не входил в указанный заказ",
        )

    duplicate = await db.scalar(
        select(Review.id).where(
            Review.user_id == user.id,
            Review.order_id == order.id,
            Review.product_id == payload.product_id,
        )
    )
    if duplicate is not None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Вы уже оставили отзыв на этот товар по данному заказу",
        )

    product = await db.get(Product, payload.product_id)
    if product is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Товар не найден")

    raw_photos: list[str] = []
    if payload.photo_urls:
        raw_photos.extend([p for p in payload.photo_urls if p])
    elif payload.photo_url:
        raw_photos.append(payload.photo_url)

    if len(raw_photos) > 5:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="К отзыву можно прикрепить не более 5 фото")

    clean_photos: list[str] = []
    for p_url in raw_photos:
        # Только имя файла, которое выдаёт наш загрузчик. Иначе через «../» можно указать любой файл сервера
        if not re.fullmatch(r"/uploads/reviews/[0-9a-f]{32}\.jpg", p_url):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Некорректная ссылка на фото")
        if p_url not in clean_photos:
            clean_photos.append(p_url)

    photo_clean: str | None = clean_photos[0] if clean_photos else None

    author_name = (user.first_name or order.customer_name or "Покупатель").strip()
    author_username = (
        user.username.strip().lstrip("@")
        if payload.show_username and user.username and user.username.strip()
        else None
    )
    user_platform = user.platform or "telegram"
    review = Review(
        product_id=product.id,
        user_id=user.id,
        order_id=order.id,
        author_name=author_name,
        author_username=author_username,
        author_platform=user_platform,
        rating=payload.rating,
        text=payload.text.strip(),
        photo_url=photo_clean,
        photos_json=json.dumps(clean_photos, ensure_ascii=False),
        status="pending",
    )
    db.add(review)
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Вы уже оставили отзыв на этот товар по данному заказу",
        ) from exc
    await db.refresh(review)

    # Мгновенное уведомление продавцу в Telegram о новом отзыве на модерации (с кнопками Одобрить / Отклонить)
    bot = get_bot()
    if bot is not None and settings.admin_tg_ids:
        stars_str = "★" * review.rating + "☆" * (5 - review.rating)
        plat_tag = "MAX" if user_platform == "max" else "Telegram"
        uname_part = f" (@{html.escape(user.username.lstrip('@'))})" if user.username else ""
        msg_lines = [
            f"<b>Новый отзыв ждёт модерации</b> · {stars_str}",
            "",
            f"Товар: <b>{html.escape(product.name)}</b> (заказ #{html.escape(order.order_number)})",
            f"Клиент: <b>{html.escape(author_name)}</b>{uname_part} · {plat_tag}",
        ]
        if review.text:
            msg_lines.extend(["", f"«{html.escape(review.text[:500])}»"])
        kb_rows: list[list[InlineKeyboardButton]] = []
        if clean_photos:
            msg_lines.append(
                f"\nПрикреплено фото: <b>{len(clean_photos)} шт.</b> "
                "<i>(проверьте снимки в Панели продавца перед публикацией)</i>"
            )
            adm_btn = build_storefront_button("Проверить фото и модерировать", path="/admin?tab=reviews")
            if adm_btn is not None:
                kb_rows.append([adm_btn])
        else:
            kb_rows.append(
                [
                    InlineKeyboardButton(
                        text="Одобрить и опубликовать", callback_data=f"adm_rev:{review.id}:approved"
                    ),
                    InlineKeyboardButton(text="Отклонить", callback_data=f"adm_rev:{review.id}:rejected"),
                ]
            )
            adm_btn = build_storefront_button("Панель продавца", path="/admin?tab=reviews")
            if adm_btn is not None:
                kb_rows.append([adm_btn])

        alert_markup = InlineKeyboardMarkup(inline_keyboard=kb_rows)
        alert_html = "\n".join(msg_lines)
        for admin_tg_id in settings.admin_tg_ids:
            try:
                await bot.send_message(
                    chat_id=admin_tg_id,
                    text=alert_html,
                    reply_markup=alert_markup,
                    parse_mode="HTML",
                )
            except Exception as exc:
                logger.warning("Не удалось отправить уведомление о новом отзыве админу %s: %s", admin_tg_id, exc)

    return UserReviewSummaryOut(
        id=review.id,
        order_id=review.order_id,
        product_id=review.product_id,
        product_name=product.name,
        rating=review.rating,
        text=review.text,
        photo_url=review.photo_url,
        photo_urls=review.photo_urls,
        status=review.status,
        created_at=review.created_at,
    )
