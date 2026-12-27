from datetime import datetime, timedelta, timezone
import html
import json
import logging
from pathlib import Path
import re
from typing import Any
import uuid

from aiogram.types import FSInputFile, InlineKeyboardButton, InlineKeyboardMarkup, InputMediaPhoto
from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile, status
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.bot.runner import get_bot
from app.config import BACKEND_DIR, settings
from app.database import digits_only, get_db, normalize_ru
from app.models import Category, Order, OrderItem, Product, Review, ShopSettings, User
from app.routers.orders import _order_to_out
from app.routers.settings import get_or_create_shop_settings
from app.schemas import (
    AdminAudienceOut,
    AdminCategoryCreate,
    AdminCategoryOut,
    AdminCategoryUpdate,
    AdminOrderStatusPatch,
    AdminOzonShippingQuoteRequest,
    AdminProductOut,
    AdminProductUpsert,
    AdminRecentUserOut,
    AdminReviewModerationPatch,
    AdminReviewOut,
    AdminSavedCartUserOut,
    AdminShopSettingsData,
    AdminShopSettingsUpdate,
    AdminStatsOut,
    OrderOut,
    SavedCartLineOut,
    TopProductStatOut,
)
from app.security import require_admin
from app.services.image_upload import (
    delete_uploaded_file_safely,
    save_validated_image,
    save_validated_product_media,
)
from app.services.max_bot import send_max_message
from app.services.order_service import set_ozon_delivery_fee_and_issue_invoice, update_order_status
from app.services.review_service import recalculate_product_rating

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/admin", tags=["admin"], dependencies=[Depends(require_admin)])

_RU_TRANSLIT = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "e", "ж": "zh",
    "з": "z", "и": "i", "й": "y", "к": "k", "л": "l", "м": "m", "н": "n", "о": "o",
    "п": "p", "р": "r", "с": "s", "т": "t", "у": "u", "ф": "f", "х": "h", "ц": "ts",
    "ч": "ch", "ш": "sh", "щ": "sch", "ъ": "", "ы": "y", "ь": "", "э": "e", "ю": "yu", "я": "ya",
}


def _slugify(text: str) -> str:
    lowered = text.strip().lower()
    transliterated = "".join(_RU_TRANSLIT.get(ch, ch) for ch in lowered)
    slug = re.sub(r"[^a-z0-9]+", "-", transliterated).strip("-")
    return slug or f"item-{uuid.uuid4().hex[:6]}"


def _to_admin_product(p: Product) -> AdminProductOut:
    return AdminProductOut(
        id=p.id,
        category_id=p.category_id,
        category_slug=p.category.slug,
        category_name=p.category.name,
        slug=p.slug,
        name=p.name,
        short_description=p.short_description,
        description=p.description,
        composition=p.composition,
        shelf_life=p.shelf_life,
        unit_type=p.unit_type,  # type: ignore[arg-type]
        price_per_unit_rub=p.price_per_unit_rub,
        old_price_per_unit_rub=p.old_price_per_unit_rub,
        discount_percent=p.discount_percent,
        price_per_kg_rub=p.price_per_kg_rub,
        stock_quantity=p.stock_quantity,
        in_stock=p.in_stock,
        allow_jar_packaging=p.allow_jar_packaging,
        images=p.images,
        popularity_score=p.popularity_score,
        rating_avg_x10=p.rating_avg_x10,
        reviews_count=p.reviews_count,
        is_active=p.is_active,
    )


@router.get("/stats", response_model=AdminStatsOut)
async def get_admin_stats(db: AsyncSession = Depends(get_db)) -> AdminStatsOut:
    paid_count = int(
        (await db.scalar(select(func.count(Order.id)).where(Order.payment_status == "paid"))) or 0
    )
    active_count = int(
        (
            await db.scalar(
                select(func.count(Order.id)).where(
                    Order.payment_status == "paid",
                    Order.order_status.in_(["new", "assembling", "delivering"]),
                )
            )
        )
        or 0
    )
    ozon_wait_count = int(
        (
            await db.scalar(
                select(func.count(Order.id)).where(
                    Order.payment_status == "awaiting_delivery_quote",
                    Order.order_status != "cancelled",
                )
            )
        )
        or 0
    )
    total_rev = int(
        (
            await db.scalar(
                select(func.coalesce(func.sum(Order.total_payable_rub), 0)).where(
                    Order.payment_status == "paid"
                )
            )
        )
        or 0
    )
    total_charity = int(
        (
            await db.scalar(
                select(func.coalesce(func.sum(Order.charity_amount_rub), 0)).where(
                    Order.payment_status == "paid"
                )
            )
        )
        or 0
    )

    # «Сегодня» считаем по московскому времени, а не по UTC (иначе с 00:00 до 03:00 выручка дня обнуляется раньше времени)
    msk = timezone(timedelta(hours=3))
    start_of_day = datetime.now(msk).replace(hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc)
    today_rev = int(
        (
            await db.scalar(
                select(func.coalesce(func.sum(Order.total_payable_rub), 0)).where(
                    Order.payment_status == "paid",
                    Order.paid_at >= start_of_day,
                )
            )
        )
        or 0
    )

    pending_revs = int(
        (await db.scalar(select(func.count(Review.id)).where(Review.status == "pending"))) or 0
    )

    low_rows = (
        await db.scalars(
            select(Product)
            .options(selectinload(Product.category))
            .where(
                Product.is_active.is_(True),
                or_(
                    (Product.unit_type == "weight") & (Product.stock_quantity < 500),
                    (Product.unit_type == "piece") & (Product.stock_quantity < 3),
                ),
            )
            .order_by(Product.stock_quantity.asc())
            .limit(20)
        )
    ).all()

    top_rows = (
        await db.execute(
            select(
                OrderItem.product_id,
                OrderItem.product_name_snapshot,
                func.count(OrderItem.id).label("cnt"),
                func.coalesce(func.sum(OrderItem.line_total_rub), 0).label("rev"),
            )
            .join(Order, OrderItem.order_id == Order.id)
            .where(Order.payment_status == "paid", OrderItem.product_id.is_not(None))
            .group_by(OrderItem.product_id, OrderItem.product_name_snapshot)
            .order_by(func.sum(OrderItem.line_total_rub).desc())
            .limit(5)
        )
    ).all()

    return AdminStatsOut(
        paid_orders_count=paid_count,
        active_orders_count=active_count,
        awaiting_ozon_quote_count=ozon_wait_count,
        total_revenue_rub=total_rev,
        today_revenue_rub=today_rev,
        total_charity_rub=total_charity,
        pending_reviews_count=pending_revs,
        low_stock_products=[_to_admin_product(p) for p in low_rows],
        top_products=[
            TopProductStatOut(
                product_id=int(r[0]),
                product_name=str(r[1]),
                orders_count=int(r[2]),
                revenue_rub=int(r[3]),
            )
            for r in top_rows
        ],
    )


# --- Заказы ---


@router.get("/orders", response_model=list[OrderOut])
async def admin_list_orders(
    status_filter: str = Query(default="all"),
    q: str | None = Query(default=None),
    db: AsyncSession = Depends(get_db),
) -> list[OrderOut]:
    stmt = (
        select(Order)
        .options(selectinload(Order.items), selectinload(Order.user))
        .order_by(Order.created_at.desc())
        .limit(200)
    )

    if status_filter == "active":
        stmt = stmt.where(Order.order_status.in_(["new", "assembling", "delivering"]))
    elif status_filter == "awaiting_ozon":
        stmt = stmt.where(
            Order.payment_status == "awaiting_delivery_quote",
            Order.order_status != "cancelled",
        )
    elif status_filter in ("new", "assembling", "delivering", "completed", "cancelled"):
        stmt = stmt.where(Order.order_status == status_filter)

    if q and q.strip():
        needle = normalize_ru(q)
        phone_digits = digits_only(q)
        conditions = [
            func.norm_ru(Order.order_number).contains(needle),
            func.norm_ru(Order.customer_name).contains(needle),
            func.norm_ru(Order.customer_phone).contains(needle),
            func.norm_ru(Order.delivery_address).contains(needle),
        ]
        if len(phone_digits) >= 3:
            # Если вводят 8921... а в базе +7 (921)..., ищем также без ведущей 8/7
            tail_digits = (
                phone_digits[1:]
                if len(phone_digits) == 11 and phone_digits[0] in ("7", "8")
                else phone_digits
            )
            conditions.append(func.digits_only(Order.customer_phone).contains(tail_digits))
        stmt = stmt.where(or_(*conditions))

    rows = (await db.scalars(stmt)).all()
    return [_order_to_out(o) for o in rows]


@router.patch("/orders/{order_number}/status", response_model=OrderOut)
async def admin_patch_order_status(
    order_number: str,
    payload: AdminOrderStatusPatch,
    db: AsyncSession = Depends(get_db),
) -> OrderOut:
    updated = await update_order_status(db=db, order_number=order_number, new_status=payload.order_status)
    return _order_to_out(updated)


@router.post("/orders/{order_number}/ozon-quote", response_model=OrderOut)
async def admin_issue_ozon_shipping_invoice(
    order_number: str,
    payload: AdminOzonShippingQuoteRequest,
    db: AsyncSession = Depends(get_db),
) -> OrderOut:
    updated = await set_ozon_delivery_fee_and_issue_invoice(
        db=db,
        order_number=order_number,
        delivery_fee_rub=payload.delivery_fee_rub,
    )
    return _order_to_out(updated)


@router.post("/orders/{order_number}/ozon-remind")
async def admin_remind_buyer_ozon_pvz(
    order_number: str,
    db: AsyncSession = Depends(get_db),
) -> dict[str, bool]:
    order = await db.scalar(
        select(Order).options(selectinload(Order.user)).where(Order.order_number == order_number)
    )
    if order is None or order.user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Покупатель или заказ не найден")

    reminder_html = (
        f"<b>Заказ #{html.escape(order.order_number)} · Выберите ПВЗ в приложении Ozon</b>\n\n"
        f"Мы создали заявку на доставку в приложении Ozon по вашему номеру <b>{html.escape(order.customer_phone)}</b>.\n"
        "Пожалуйста, откройте приложение Ozon и выберите удобный пункт выдачи — "
        "сразу после этого мы пришлём сюда единую ссылку на оплату заказа."
    )

    delivered = False
    if order.user.platform == "max" and order.user.max_user_id:
        delivered = await send_max_message(user_id=order.user.max_user_id, text_html=reminder_html)
    elif order.user.tg_id > 0:
        bot = get_bot()
        if bot is not None:
            try:
                await bot.send_message(chat_id=order.user.tg_id, text=reminder_html, parse_mode="HTML")
                delivered = True
            except Exception as exc:
                logger.warning("Не удалось отправить напоминание ПВЗ покупателю %s: %s", order.user.tg_id, exc)
    return {"ok": delivered}


@router.get("/audience", response_model=AdminAudienceOut)
async def admin_get_audience_and_carts(db: AsyncSession = Depends(get_db)) -> AdminAudienceOut:
    """Аналитика аудитории ботов (ТГ + MAX), активности и текущих сохранённых (неоформленных) корзин."""
    now = datetime.now(timezone.utc)
    cutoff_24h = now - timedelta(hours=24)
    cutoff_7d = now - timedelta(days=7)

    total_users = int((await db.scalar(select(func.count(User.id)))) or 0)
    max_users = int((await db.scalar(select(func.count(User.id)).where(User.platform == "max"))) or 0)
    telegram_users = max(0, total_users - max_users)

    active_24h = int(
        (await db.scalar(select(func.count(User.id)).where(User.last_seen_at >= cutoff_24h))) or 0
    )
    active_7d = int(
        (await db.scalar(select(func.count(User.id)).where(User.last_seen_at >= cutoff_7d))) or 0
    )

    shop_cfg = await get_or_create_shop_settings(db)

    # Собираем все непустые сохранённые корзины покупателей
    cart_users = (
        await db.scalars(
            select(User)
            .where(User.saved_cart_json != "[]", User.saved_cart_json != "")
            .order_by(User.saved_cart_updated_at.desc(), User.last_seen_at.desc())
            .limit(100)
        )
    ).all()

    parsed_carts: list[tuple[User, list[dict[str, Any]]]] = []
    needed_product_ids: set[int] = set()
    for u in cart_users:
        try:
            raw_items = json.loads(u.saved_cart_json or "[]")
            if isinstance(raw_items, list) and raw_items:
                clean_list = [x for x in raw_items if isinstance(x, dict) and "product_id" in x]
                if clean_list:
                    parsed_carts.append((u, clean_list))
                    for x in clean_list:
                        needed_product_ids.add(int(x["product_id"]))
        except (ValueError, TypeError):
            continue

    products_by_id: dict[int, Product] = {}
    if needed_product_ids:
        prod_rows = (await db.scalars(select(Product).where(Product.id.in_(list(needed_product_ids))))).all()
        products_by_id = {p.id: p for p in prod_rows}

    saved_carts_out: list[AdminSavedCartUserOut] = []
    saved_carts_total_rub = 0

    for u, raw_list in parsed_carts:
        lines_out: list[SavedCartLineOut] = []
        user_cart_rub = 0
        user_cart_grams = 0
        for entry in raw_list:
            pid = int(entry.get("product_id", 0))
            qty = max(1, int(entry.get("quantity", 0)))
            pkg = str(entry.get("packaging_type") or "bag")
            prod = products_by_id.get(pid)
            if prod is None:
                continue

            if prod.unit_type == "weight":
                base_rub = (prod.price_per_unit_rub * qty) // 100
                user_cart_grams += qty
            else:
                base_rub = prod.price_per_unit_rub * qty
                user_cart_grams += 350 * qty

            pkg_rub = 0
            if prod.allow_jar_packaging:
                if pkg == "jar_500g":
                    units = max(1, (qty + 499) // 500) if prod.unit_type == "weight" else qty
                    pkg_rub = units * shop_cfg.jar_500g_price_rub
                elif pkg == "jar_1kg":
                    units = max(1, (qty + 999) // 1000) if prod.unit_type == "weight" else qty
                    pkg_rub = units * shop_cfg.jar_1kg_price_rub

            line_rub = base_rub + pkg_rub
            user_cart_rub += line_rub
            lines_out.append(
                SavedCartLineOut(
                    product_id=prod.id,
                    product_name=prod.name,
                    unit_type=prod.unit_type,
                    quantity=qty,
                    packaging_type=pkg,
                    line_total_rub=line_rub,
                )
            )

        if lines_out:
            saved_carts_total_rub += user_cart_rub
            saved_carts_out.append(
                AdminSavedCartUserOut(
                    user_id=u.id,
                    platform=u.platform or "telegram",
                    tg_id=u.tg_id if u.tg_id > 0 else 0,
                    max_user_id=u.max_user_id,
                    first_name=u.first_name or "Покупатель",
                    username=u.username,
                    phone=u.phone,
                    cart_total_rub=user_cart_rub,
                    cart_weight_grams=user_cart_grams,
                    cart_updated_at=u.saved_cart_updated_at,
                    last_seen_at=u.last_seen_at,
                    items=lines_out,
                )
            )

    # Последние 50 активных пользователей с числом оплаченных заказов, суммой покупок и списком того, что покупали
    recent_rows = (
        await db.execute(
            select(
                User,
                func.count(Order.id).label("paid_cnt"),
                func.coalesce(func.sum(Order.total_payable_rub), 0).label("paid_sum"),
            )
            .outerjoin(Order, (Order.user_id == User.id) & (Order.payment_status == "paid"))
            .group_by(User.id)
            .order_by(User.last_seen_at.desc(), User.id.desc())
            .limit(50)
        )
    ).all()

    buyer_ids_with_purchases = [u.id for u, paid_cnt, _ in recent_rows if int(paid_cnt or 0) > 0]
    purchased_by_user: dict[int, list[str]] = {}
    if buyer_ids_with_purchases:
        item_rows = (
            await db.execute(
                select(Order.user_id, OrderItem.product_name_snapshot)
                .join(Order, OrderItem.order_id == Order.id)
                .where(
                    Order.user_id.in_(buyer_ids_with_purchases),
                    Order.payment_status == "paid",
                )
                .order_by(Order.created_at.desc(), OrderItem.id.asc())
            )
        ).all()
        for uid_val, pname in item_rows:
            if uid_val is None or not pname:
                continue
            lst = purchased_by_user.setdefault(int(uid_val), [])
            if pname not in lst:
                lst.append(str(pname))

    def _summarize_purchases(uid: int) -> str:
        names = purchased_by_user.get(uid) or []
        if not names:
            return ""
        if len(names) <= 4:
            return ", ".join(names)
        return ", ".join(names[:4]) + f" и ещё {len(names) - 4}"

    recent_users_out = [
        AdminRecentUserOut(
            user_id=u.id,
            platform=u.platform or "telegram",
            tg_id=u.tg_id if u.tg_id > 0 else 0,
            max_user_id=u.max_user_id,
            first_name=u.first_name or "Покупатель",
            username=u.username,
            phone=u.phone,
            bonus_balance_rub=u.bonus_balance_rub,
            paid_orders_count=int(paid_cnt or 0),
            total_spent_rub=int(paid_sum or 0),
            purchased_summary=_summarize_purchases(u.id),
            last_seen_at=u.last_seen_at,
            created_at=u.created_at,
        )
        for u, paid_cnt, paid_sum in recent_rows
    ]

    return AdminAudienceOut(
        total_users=total_users,
        telegram_users=telegram_users,
        max_users=max_users,
        active_24h=active_24h,
        active_7d=active_7d,
        saved_carts_count=len(saved_carts_out),
        saved_carts_total_rub=saved_carts_total_rub,
        saved_carts=saved_carts_out,
        recent_users=recent_users_out,
    )


# --- Категории ---


@router.get("/categories", response_model=list[AdminCategoryOut])
async def admin_list_categories(db: AsyncSession = Depends(get_db)) -> list[AdminCategoryOut]:
    rows = (
        await db.scalars(select(Category).order_by(Category.sort_order.asc(), Category.id.asc()))
    ).all()
    return [AdminCategoryOut.model_validate(c) for c in rows]


@router.post("/categories", response_model=AdminCategoryOut, status_code=status.HTTP_201_CREATED)
async def admin_create_category(
    payload: AdminCategoryCreate,
    db: AsyncSession = Depends(get_db),
) -> AdminCategoryOut:
    base_slug = _slugify(payload.slug or payload.name)
    slug = base_slug
    if await db.scalar(select(Category.id).where(Category.slug == slug)) is not None:
        slug = f"{base_slug}-{uuid.uuid4().hex[:4]}"

    cat = Category(
        slug=slug,
        name=payload.name.strip(),
        sort_order=payload.sort_order,
        is_active=payload.is_active,
    )
    db.add(cat)
    await db.commit()
    await db.refresh(cat)
    return AdminCategoryOut.model_validate(cat)


@router.patch("/categories/{category_id}", response_model=AdminCategoryOut)
async def admin_update_category(
    category_id: int,
    payload: AdminCategoryUpdate,
    db: AsyncSession = Depends(get_db),
) -> AdminCategoryOut:
    cat = await db.get(Category, category_id)
    if cat is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Категория не найдена")
    if payload.name is not None:
        cat.name = payload.name.strip()
    if payload.sort_order is not None:
        cat.sort_order = payload.sort_order
    if payload.is_active is not None:
        cat.is_active = payload.is_active
    await db.commit()
    await db.refresh(cat)
    return AdminCategoryOut.model_validate(cat)


# --- Товары и склад ---


@router.get("/products", response_model=list[AdminProductOut])
async def admin_list_products(db: AsyncSession = Depends(get_db)) -> list[AdminProductOut]:
    rows = (
        await db.scalars(
            select(Product)
            .options(selectinload(Product.category))
            .order_by(Product.category_id.asc(), Product.id.asc())
        )
    ).all()
    return [_to_admin_product(p) for p in rows]


@router.post("/products/upload-photo")
async def admin_upload_product_photo(file: UploadFile = File(...)) -> dict[str, str]:
    url = await save_validated_product_media(file)
    return {"image_url": url}


@router.post("/products", response_model=AdminProductOut, status_code=status.HTTP_201_CREATED)
async def admin_create_product(
    payload: AdminProductUpsert,
    db: AsyncSession = Depends(get_db),
) -> AdminProductOut:
    cat = await db.get(Category, payload.category_id)
    if cat is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Категория не найдена")

    base_slug = _slugify(payload.slug or payload.name)
    slug = base_slug
    if await db.scalar(select(Product.id).where(Product.slug == slug)) is not None:
        slug = f"{base_slug}-{uuid.uuid4().hex[:4]}"

    clean_old_price = (
        payload.old_price_per_unit_rub
        if (payload.old_price_per_unit_rub and payload.old_price_per_unit_rub > payload.price_per_unit_rub)
        else None
    )
    product = Product(
        category_id=cat.id,
        slug=slug,
        name=payload.name.strip(),
        short_description=payload.short_description.strip(),
        description=payload.description.strip(),
        composition=payload.composition.strip(),
        shelf_life=payload.shelf_life.strip(),
        unit_type=payload.unit_type,
        price_per_unit_rub=payload.price_per_unit_rub,
        old_price_per_unit_rub=clean_old_price,
        stock_quantity=payload.stock_quantity,
        allow_jar_packaging=payload.allow_jar_packaging,
        images_json=json.dumps(payload.images, ensure_ascii=False),
        popularity_score=payload.popularity_score,
        is_active=payload.is_active,
    )
    db.add(product)
    await db.commit()
    loaded = await db.scalar(
        select(Product).options(selectinload(Product.category)).where(Product.id == product.id)
    )
    assert loaded is not None
    return _to_admin_product(loaded)


@router.put("/products/{product_id}", response_model=AdminProductOut)
async def admin_update_product(
    product_id: int,
    payload: AdminProductUpsert,
    db: AsyncSession = Depends(get_db),
) -> AdminProductOut:
    product = await db.get(Product, product_id)
    if product is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Товар не найден")
    cat = await db.get(Category, payload.category_id)
    if cat is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Категория не найдена")

    product.category_id = cat.id
    product.name = payload.name.strip()
    product.short_description = payload.short_description.strip()
    product.description = payload.description.strip()
    product.composition = payload.composition.strip()
    product.shelf_life = payload.shelf_life.strip()
    product.unit_type = payload.unit_type
    product.price_per_unit_rub = payload.price_per_unit_rub
    product.old_price_per_unit_rub = (
        payload.old_price_per_unit_rub
        if (payload.old_price_per_unit_rub and payload.old_price_per_unit_rub > payload.price_per_unit_rub)
        else None
    )
    product.stock_quantity = payload.stock_quantity
    product.allow_jar_packaging = payload.allow_jar_packaging
    product.images_json = json.dumps(payload.images, ensure_ascii=False)
    product.popularity_score = payload.popularity_score
    product.is_active = payload.is_active

    await db.commit()
    loaded = await db.scalar(
        select(Product).options(selectinload(Product.category)).where(Product.id == product.id)
    )
    assert loaded is not None
    return _to_admin_product(loaded)


@router.patch("/products/{product_id}/stock", response_model=AdminProductOut)
async def admin_quick_patch_stock(
    product_id: int,
    payload: dict[str, int],
    db: AsyncSession = Depends(get_db),
) -> AdminProductOut:
    product = await db.get(Product, product_id)
    if product is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Товар не найден")
    next_stock = int(payload.get("stock_quantity", product.stock_quantity))
    if next_stock < 0:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Остаток не может быть отрицательным")
    product.stock_quantity = next_stock
    await db.commit()
    loaded = await db.scalar(
        select(Product).options(selectinload(Product.category)).where(Product.id == product.id)
    )
    assert loaded is not None
    return _to_admin_product(loaded)


@router.delete("/products/{product_id}")
async def admin_delete_product(
    product_id: int,
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    product = await db.get(Product, product_id)
    if product is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Товар не найден")

    used_in_orders = await db.scalar(
        select(OrderItem.id).where(OrderItem.product_id == product_id).limit(1)
    )
    has_reviews = await db.scalar(
        select(Review.id).where(Review.product_id == product_id).limit(1)
    )
    if used_in_orders is not None or has_reviews is not None:
        product.is_active = False
        product.stock_quantity = 0
        await db.commit()
        return {"deleted": False, "archived": True}

    await db.delete(product)
    await db.commit()
    return {"deleted": True, "archived": False}


# --- Модерация отзывов + автопубликация в Telegram-канал отзывов (опционально) ---


def _resolve_channel_target(raw_channel: str) -> int | str:
    val = raw_channel.strip()
    if val.startswith("https://t.me/"):
        slug = val.removeprefix("https://t.me/").strip("/")
        return f"@{slug}" if slug and not slug.startswith("+") else val
    if val.startswith("-100") and val[1:].isdigit():
        return int(val)
    if val.isdigit() and len(val) >= 8:
        # Если администратор вставил числовой ID канала без префикса -100 (например 5754358998)
        return int(f"-100{val}")
    if val.lstrip("-").isdigit():
        return int(val)
    return val if val.startswith("@") else f"@{val}"


def _format_qty_label_int(unit_type: str | None, qty: int | None) -> str:
    if not unit_type or not qty or qty <= 0:
        return ""
    if unit_type == "piece":
        return f"{qty} шт."
    if qty >= 1000 and qty % 1000 == 0:
        return f"{qty // 1000} кг"
    if qty >= 1000 and qty % 100 == 0:
        return f"{qty // 1000},{(qty % 1000) // 100} кг"
    return f"{qty} г"


async def _publish_approved_review_to_channel(
    channel_id: str,
    review: Review,
    product_name: str,
    review_seq_num: int = 1,
    purchased_label: str = "",
    order_items_summary: list[tuple[int | None, str, str]] | None = None,
    shop_cfg: ShopSettings | None = None,
) -> None:
    bot = get_bot()
    if bot is None or not channel_id.strip():
        return

    stars = "★" * review.rating + "☆" * (5 - review.rating)
    header = f"<b>Отзыв №{review_seq_num}</b>  ·  {stars}"

    raw_author = (review.author_name or "Покупатель").replace("(локальный тест)", "").strip() or "Покупатель"
    author_display = html.escape(raw_author)
    if review.author_username and review.author_username.lstrip("@") != "local_buyer":
        clean_uname = html.escape(review.author_username.lstrip("@"))
        author_display = f"{author_display} (@{clean_uname})"

    caption_lines: list[str] = [header]

    if review.text.strip():
        caption_lines.extend(["", f"«{html.escape(review.text.strip())}»"])

    caption_lines.append("")
    items_list = order_items_summary or []
    if len(items_list) > 1:
        caption_lines.append("<b>Товары в заказе:</b>")
        for pid, pname, pqty in items_list[:5]:
            qty_part = f" ({html.escape(pqty)})" if pqty else ""
            if pid == review.product_id:
                caption_lines.append(f"• <b>{html.escape(pname)}</b>{qty_part}")
            else:
                caption_lines.append(f"• {html.escape(pname)}{qty_part}")
        if len(items_list) > 5:
            caption_lines.append(f"• <i>и ещё {len(items_list) - 5} поз.</i>")
    else:
        qty_suffix = f" ({html.escape(purchased_label)})" if purchased_label else ""
        caption_lines.append(f"<b>Товар:</b> {html.escape(product_name)}{qty_suffix}")

    plat_label = (
        "заказ в MAX" if getattr(review, "author_platform", "telegram") == "max" else "заказ в Telegram"
    )
    caption_lines.extend(["", f"<i>Покупатель: {author_display} · {plat_label}</i>"])
    text_html = "\n".join(caption_lines)

    bot_handle = (settings.bot_username or "orexa_shop_bot").lstrip("@")
    tg_store_url = f"https://t.me/{bot_handle}"
    max_store_url = (
        shop_cfg.max_bot_url.strip()
        if (shop_cfg and shop_cfg.max_bot_url and shop_cfg.max_bot_url.strip().startswith("https://"))
        else ""
    )
    btn_row: list[InlineKeyboardButton] = [
        InlineKeyboardButton(text="Магазин в Telegram", url=tg_store_url)
    ]
    if max_store_url:
        btn_row.append(InlineKeyboardButton(text="Магазин в MAX", url=max_store_url))

    markup = InlineKeyboardMarkup(inline_keyboard=[btn_row])
    target = _resolve_channel_target(channel_id)

    uploads_root = (BACKEND_DIR / "uploads").resolve()
    valid_files: list[Path] = []
    for p_url in review.photo_urls[:5]:
        if p_url and p_url.startswith("/uploads/"):
            candidate = (BACKEND_DIR / p_url.lstrip("/")).resolve()
            if candidate.is_relative_to(uploads_root) and candidate.is_file():
                valid_files.append(candidate)

    try:
        if len(valid_files) >= 2 and hasattr(bot, "send_media_group"):
            links_footer = f'\n\n<a href="{html.escape(tg_store_url)}">Магазин в Telegram</a>'
            if max_store_url:
                links_footer += f'  ·  <a href="{html.escape(max_store_url)}">Магазин в MAX</a>'
            album_caption = (text_html[: max(0, 1024 - len(links_footer))] + links_footer)[:1024]
            media = [
                InputMediaPhoto(
                    media=FSInputFile(str(fpath)),
                    caption=album_caption if idx == 0 else None,
                    parse_mode="HTML" if idx == 0 else None,
                )
                for idx, fpath in enumerate(valid_files)
            ]
            await bot.send_media_group(chat_id=target, media=media)
            return
        if len(valid_files) >= 1:
            await bot.send_photo(
                chat_id=target,
                photo=FSInputFile(str(valid_files[0])),
                caption=text_html[:1024],
                parse_mode="HTML",
                reply_markup=markup,
            )
            return
        await bot.send_message(chat_id=target, text=text_html, parse_mode="HTML", reply_markup=markup)
    except Exception as exc:
        logger.warning("Не удалось опубликовать отзыв в канал %s: %s", channel_id, exc)


@router.get("/reviews", response_model=list[AdminReviewOut])
async def admin_list_reviews(
    status_filter: str = Query(default="all"),
    db: AsyncSession = Depends(get_db),
) -> list[AdminReviewOut]:
    stmt = (
        select(Review, Order.order_number)
        .join(Order, Review.order_id == Order.id)
        .options(selectinload(Review.product))
        .order_by(Review.created_at.desc())
        .limit(200)
    )
    if status_filter in ("pending", "approved", "rejected"):
        stmt = stmt.where(Review.status == status_filter)

    rows = (await db.execute(stmt)).all()
    out: list[AdminReviewOut] = []
    for rev, order_num in rows:
        out.append(
            AdminReviewOut(
                id=rev.id,
                order_id=rev.order_id,
                order_number=str(order_num),
                product_id=rev.product_id,
                product_name=rev.product.name if rev.product else "Товар",
                author_name=rev.author_name,
                author_username=rev.author_username,
                author_platform=getattr(rev, "author_platform", "telegram") or "telegram",
                rating=rev.rating,
                text=rev.text,
                photo_url=rev.photo_urls[0] if rev.photo_urls else rev.photo_url,
                photo_urls=rev.photo_urls,
                status=rev.status,
                created_at=rev.created_at,
            )
        )
    return out


async def moderate_review_by_id(
    db: AsyncSession,
    review_id: int,
    new_status: str,
) -> AdminReviewOut:
    rev = await db.scalar(
        select(Review).options(selectinload(Review.product)).where(Review.id == review_id)
    )
    if rev is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Отзыв не найден")

    was_already_approved = rev.status == "approved"
    if new_status == "rejected":
        # Физически удаляем фото отклонённого отзыва с диска сервера, чтобы не копить мусор
        for p_url in rev.photo_urls:
            delete_uploaded_file_safely(p_url)
        rev.photo_url = None
        rev.photos_json = "[]"
    rev.status = new_status
    await db.commit()
    await recalculate_product_rating(db, rev.product_id)

    order = await db.get(Order, rev.order_id)
    product_name = rev.product.name if rev.product else "Товар"

    if new_status == "approved" and not was_already_approved:
        shop_cfg = await get_or_create_shop_settings(db)
        if shop_cfg.reviews_channel_id.strip():
            review_seq_num = int(
                (
                    await db.scalar(
                        select(func.count(Review.id)).where(
                            Review.status == "approved",
                            Review.id <= rev.id,
                        )
                    )
                )
                or 1
            )
            all_order_items = (
                await db.execute(
                    select(
                        OrderItem.product_id,
                        OrderItem.product_name_snapshot,
                        OrderItem.unit_type,
                        func.sum(OrderItem.quantity),
                    )
                    .where(OrderItem.order_id == rev.order_id)
                    .group_by(OrderItem.product_id, OrderItem.product_name_snapshot, OrderItem.unit_type)
                )
            ).all()

            items_summary: list[tuple[int | None, str, str]] = []
            purchased_lbl = ""
            for pid, pname, utype, qty_sum in all_order_items:
                lbl = _format_qty_label_int(utype, int(qty_sum)) if qty_sum else ""
                items_summary.append((pid, str(pname), lbl))
                if pid == rev.product_id:
                    purchased_lbl = lbl

            await _publish_approved_review_to_channel(
                shop_cfg.reviews_channel_id,
                rev,
                product_name,
                review_seq_num=review_seq_num,
                purchased_label=purchased_lbl,
                order_items_summary=items_summary,
                shop_cfg=shop_cfg,
            )

    return AdminReviewOut(
        id=rev.id,
        order_id=rev.order_id,
        order_number=order.order_number if order else "",
        product_id=rev.product_id,
        product_name=product_name,
        author_name=rev.author_name,
        author_username=rev.author_username,
        author_platform=getattr(rev, "author_platform", "telegram") or "telegram",
        rating=rev.rating,
        text=rev.text,
        photo_url=rev.photo_urls[0] if rev.photo_urls else rev.photo_url,
        photo_urls=rev.photo_urls,
        status=rev.status,
        created_at=rev.created_at,
    )


@router.patch("/reviews/{review_id}", response_model=AdminReviewOut)
async def admin_moderate_review(
    review_id: int,
    payload: AdminReviewModerationPatch,
    db: AsyncSession = Depends(get_db),
) -> AdminReviewOut:
    return await moderate_review_by_id(db=db, review_id=review_id, new_status=payload.status)


# --- Гибкие настройки магазина ---


@router.get("/settings", response_model=AdminShopSettingsData)
async def admin_get_settings(db: AsyncSession = Depends(get_db)) -> AdminShopSettingsData:
    row = await get_or_create_shop_settings(db)
    keys_ok = bool(settings.tbank_terminal_key.strip() and settings.tbank_secret_key.strip())
    return AdminShopSettingsData(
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
        tg_channel_url=row.tg_channel_url or "",
        max_channel_url=row.max_channel_url or "",
        max_bot_url=row.max_bot_url or "",
        seller_legal_name=row.seller_legal_name or "",
        seller_inn=row.seller_inn or "",
        seller_ogrnip=row.seller_ogrnip or "",
        payment_mode=row.payment_mode,  # type: ignore[arg-type]
        tbank_send_receipt=bool(row.tbank_send_receipt),
        tbank_taxation=row.tbank_taxation or "usn_income",  # type: ignore[arg-type]
        tbank_vat=row.tbank_vat or "none",  # type: ignore[arg-type]
        reviews_channel_id=row.reviews_channel_id,
        support_forum_chat_id=row.support_forum_chat_id or "",
        tbank_keys_configured=keys_ok,
    )


@router.put("/settings", response_model=AdminShopSettingsData)
async def admin_update_settings(
    payload: AdminShopSettingsUpdate,
    db: AsyncSession = Depends(get_db),
) -> AdminShopSettingsData:
    row = await get_or_create_shop_settings(db)
    if payload.payment_mode in ("tbank_test", "tbank_live"):
        if not (settings.tbank_terminal_key.strip() and settings.tbank_secret_key.strip()):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Сначала пропишите TBANK_TERMINAL_KEY и TBANK_SECRET_KEY в .env на сервере",
            )

    for field_name, val in payload.model_dump().items():
        if field_name == "support_tg_username" and isinstance(val, str):
            val = val.strip().lstrip("@")
        setattr(row, field_name, val.strip() if isinstance(val, str) else val)

    await db.commit()
    return await admin_get_settings(db=db)
