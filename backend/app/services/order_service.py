from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import logging
import re
import secrets

import httpx
from fastapi import HTTPException, status
from sqlalchemy import case, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.config import settings
from app.database import normalize_ru
from app.models import BonusLedger, Order, OrderItem, Product, SavedAddress, ShopSettings, User
from app.routers.settings import get_or_create_shop_settings
from app.schemas import CartItemInput, CartLineQuoteOut, CartQuoteOut, CreateOrderRequest, UpdateOrderContactRequest
from app.services.tbank import build_tbank_receipt, cancel_tbank_payment, init_tbank_payment

logger = logging.getLogger(__name__)

OrderPaidCallback = Callable[[Order], Awaitable[None]]
OrderStatusCallback = Callable[[Order], Awaitable[None]]
OrderContactUpdatedCallback = Callable[[Order], Awaitable[None]]
OrderRefundAlertCallback = Callable[[Order, bool, str], Awaitable[None]]

on_order_paid_callbacks: list[OrderPaidCallback] = []
on_order_status_callbacks: list[OrderStatusCallback] = []
on_order_contact_updated_callbacks: list[OrderContactUpdatedCallback] = []
on_order_refund_alert_callbacks: list[OrderRefundAlertCallback] = []
on_ozon_quote_requested_callbacks: list[OrderStatusCallback] = []
on_ozon_invoice_ready_callbacks: list[OrderStatusCallback] = []

VALID_ORDER_STATUSES = ("new", "assembling", "delivering", "completed", "cancelled")

OTHER_CITIES_STOPWORDS = (
    "москва",
    "казань",
    "краснодар",
    "новосибирск",
    "екатеринбург",
    "нижний новгород",
    "ростов",
    "самара",
    "уфа",
    "челябинск",
    "махачкала",
    "грозный",
    "владивосток",
    "воронеж",
    "пермь",
    "волгоград",
    "сочи",
)


def parse_ref_tg_id(raw: str | None) -> int | None:
    """Безопасно читает ref_<tg_id>: только ASCII-цифры и не длиннее 15 знаков (иначе int падает или переполняет SQLite)."""
    value = (raw or "").strip()
    if not value.startswith("ref_"):
        return None
    digits = value[4:]
    if not (digits.isascii() and digits.isdigit()) or len(digits) > 15:
        return None
    return int(digits)


def compute_order_pay_sig(order_number: str) -> str:
    msg = f"orexa-pay:{order_number}".encode("utf-8")
    return hmac.new(settings.jwt_secret_key.encode("utf-8"), msg, hashlib.sha256).hexdigest()[:24]


def verify_order_pay_sig(order_number: str, sig: str) -> bool:
    if not order_number or not sig:
        return False
    return hmac.compare_digest(compute_order_pay_sig(order_number), sig.strip())


def build_smart_order_pay_url(order_number: str) -> str:
    base = settings.get_live_webapp_url().rstrip("/")
    sig = compute_order_pay_sig(order_number)
    return f"{base}/api/orders/{order_number}/pay?sig={sig}"


def register_order_paid_callback(cb: OrderPaidCallback) -> None:
    if cb not in on_order_paid_callbacks:
        on_order_paid_callbacks.append(cb)


def register_order_status_callback(cb: OrderStatusCallback) -> None:
    if cb not in on_order_status_callbacks:
        on_order_status_callbacks.append(cb)


def register_order_contact_updated_callback(cb: OrderContactUpdatedCallback) -> None:
    if cb not in on_order_contact_updated_callbacks:
        on_order_contact_updated_callbacks.append(cb)


def register_order_refund_alert_callback(cb: OrderRefundAlertCallback) -> None:
    if cb not in on_order_refund_alert_callbacks:
        on_order_refund_alert_callbacks.append(cb)


def register_ozon_quote_requested_callback(cb: OrderStatusCallback) -> None:
    if cb not in on_ozon_quote_requested_callbacks:
        on_ozon_quote_requested_callbacks.append(cb)


def register_ozon_invoice_ready_callback(cb: OrderStatusCallback) -> None:
    if cb not in on_ozon_invoice_ready_callbacks:
        on_ozon_invoice_ready_callbacks.append(cb)


def validate_ozon_city_address(raw_city: str) -> str:
    clean = " ".join((raw_city or "").strip().split())
    letters = re.findall(r"[а-яА-ЯёЁa-zA-Z]", clean)
    if len(letters) < 2:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Укажите город для расчёта Ozon Доставки (например: г. Москва или г. Казань)",
        )
    return clean


def validate_and_normalize_yanino_address(raw_address: str) -> str:
    clean = " ".join((raw_address or "").strip().split())
    norm = normalize_ru(clean)

    for city in OTHER_CITIES_STOPWORDS:
        if re.search(rf"\b{re.escape(city)}\b", norm):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Курьерская доставка работает только по пос. Янино-1. Для других городов выберите вкладку «Другой город РФ (Ozon)».",
            )

    # Убираем слово «Янино-1», чтобы проверить наличие самой улицы и номера дома
    without_prefix = re.sub(r"(пос\.?|поселок)?\s*янино[-\s]*1?,?", "", norm).strip()
    letters = re.findall(r"[а-яa-z]", without_prefix)
    digits = re.findall(r"\d", without_prefix)

    if len(letters) < 3 or len(digits) < 1:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Укажите улицу и номер дома в пос. Янино-1 (например: ул. Голландская, д. 5, кв. 12)",
        )

    local_area_markers = ("янино", "санкт-петербург", "спб", "кудрово", "всеволожск", "колтуши", "занев")
    if not any(m in norm for m in local_area_markers):
        clean = f"пос. Янино-1, {clean}"
    return clean


def _calc_packaging(
    product: Product,
    quantity: int,
    packaging_type: str,
    shop_cfg: ShopSettings,
) -> tuple[int, int]:
    """Возвращает (количество_единиц_тары, стоимость_тары_в_рублях)."""
    if packaging_type == "bag":
        return 1, 0

    if not product.allow_jar_packaging:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Товар «{product.name}» продаётся в собственной заводской упаковке",
        )

    if packaging_type == "jar_500g":
        units = max(1, (quantity + 499) // 500) if product.unit_type == "weight" else quantity
        return units, units * shop_cfg.jar_500g_price_rub

    if packaging_type == "jar_1kg":
        units = max(1, (quantity + 999) // 1000) if product.unit_type == "weight" else quantity
        return units, units * shop_cfg.jar_1kg_price_rub

    raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Неизвестный тип упаковки")


async def quote_cart(
    db: AsyncSession,
    items: list[CartItemInput],
    delivery_method: str,
    use_bonuses: bool,
    user: User | None,
) -> tuple[CartQuoteOut, dict[int, Product], ShopSettings]:
    shop_cfg = await get_or_create_shop_settings(db)

    if delivery_method == "pickup_yanino" and not shop_cfg.pickup_enabled:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Самовывоз сейчас отключён в настройках магазина",
        )

    product_ids = list({it.product_id for it in items})
    rows = (
        await db.scalars(
            select(Product).where(Product.id.in_(product_ids), Product.is_active.is_(True))
        )
    ).all()
    products_map = {p.id: p for p in rows}

    lines: list[CartLineQuoteOut] = []
    items_subtotal_rub = 0
    packaging_total_rub = 0

    # Суммируем запрошенное кол-во по каждому товару для проверки остатков на складе
    requested_totals: dict[int, int] = {}
    for it in items:
        product = products_map.get(it.product_id)
        if product is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Товар ID {it.product_id} не найден или снят с продажи",
            )

        if product.unit_type == "weight":
            if it.quantity < 100 or it.quantity % 100 != 0:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Вес для «{product.name}» должен быть от 100 г и кратен 100 г",
                )
            item_cost_rub = (product.price_per_unit_rub * it.quantity) // 100
        else:
            if it.quantity < 1:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Количество для «{product.name}» должно быть не менее 1 шт.",
                )
            item_cost_rub = product.price_per_unit_rub * it.quantity

        requested_totals[product.id] = requested_totals.get(product.id, 0) + it.quantity
        if requested_totals[product.id] > product.stock_quantity:
            unit_label = "г" if product.unit_type == "weight" else "шт."
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Недостаточно остатка «{product.name}»: доступно {product.stock_quantity} {unit_label}",
            )

        pkg_units, pkg_price_rub = _calc_packaging(product, it.quantity, it.packaging_type, shop_cfg)
        line_total_rub = item_cost_rub + pkg_price_rub

        items_subtotal_rub += item_cost_rub
        packaging_total_rub += pkg_price_rub

        lines.append(
            CartLineQuoteOut(
                product_id=product.id,
                product_name=product.name,
                unit_type=product.unit_type,  # type: ignore[arg-type]
                quantity=it.quantity,
                unit_price_rub=product.price_per_unit_rub,
                item_cost_rub=item_cost_rub,
                packaging_type=it.packaging_type,
                packaging_units_count=pkg_units,
                packaging_price_rub=pkg_price_rub,
                line_total_rub=line_total_rub,
            )
        )

    goods_total_rub = items_subtotal_rub + packaging_total_rub

    if delivery_method == "courier_yanino":
        if goods_total_rub >= shop_cfg.yanino_free_delivery_from_rub:
            delivery_fee_rub = 0
            amount_to_free = 0
        else:
            delivery_fee_rub = shop_cfg.yanino_delivery_fee_rub
            amount_to_free = shop_cfg.yanino_free_delivery_from_rub - goods_total_rub
    else:
        delivery_fee_rub = 0
        amount_to_free = 0

    available_bonus = user.bonus_balance_rub if user is not None else 0
    gross_total = goods_total_rub + delivery_fee_rub

    bonus_spent_rub = 0
    if use_bonuses and available_bonus > 0:
        max_by_percent = (goods_total_rub * shop_cfg.max_bonus_pay_percent) // 100
        # Оставляем минимум 10 ₽ к оплате (минимальный порог СБП Т-Банка)
        max_leaving_min_pay = max(0, gross_total - 10)
        bonus_spent_rub = min(available_bonus, max_by_percent, max_leaving_min_pay)

    total_payable_rub = gross_total - bonus_spent_rub

    charity_amount_rub = 0
    if total_payable_rub > 0 and shop_cfg.charity_percent > 0:
        charity_amount_rub = max(1, (total_payable_rub * shop_cfg.charity_percent) // 100)

    bonus_earned_rub = (total_payable_rub * shop_cfg.bonus_cashback_percent) // 100

    quote = CartQuoteOut(
        lines=lines,
        items_subtotal_rub=items_subtotal_rub,
        packaging_total_rub=packaging_total_rub,
        goods_total_rub=goods_total_rub,
        delivery_fee_rub=delivery_fee_rub,
        amount_to_free_delivery_rub=amount_to_free,
        available_bonus_rub=available_bonus,
        bonus_spent_rub=bonus_spent_rub,
        total_payable_rub=total_payable_rub,
        charity_amount_rub=charity_amount_rub,
        bonus_earned_rub=bonus_earned_rub,
    )
    return quote, products_map, shop_cfg


async def create_order(
    db: AsyncSession,
    payload: CreateOrderRequest,
    user: User | None,
) -> Order:
    quote, products_map, shop_cfg = await quote_cart(
        db=db,
        items=payload.items,
        delivery_method=payload.delivery_method,
        use_bonuses=payload.use_bonuses,
        user=user,
    )

    if shop_cfg.yanino_min_order_rub > 0 and quote.goods_total_rub < shop_cfg.yanino_min_order_rub:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Минимальная сумма товаров для заказа — {shop_cfg.yanino_min_order_rub} ₽",
        )

    if user is not None:
        open_cutoff = datetime.now(timezone.utc) - timedelta(
            minutes=max(settings.unpaid_order_ttl_minutes, settings.ozon_unpaid_ttl_minutes)
        )
        open_unpaid = int(
            (
                await db.scalar(
                    select(func.count(Order.id)).where(
                        Order.user_id == user.id,
                        Order.payment_status.in_(["pending", "awaiting_delivery_quote"]),
                        Order.order_status != "cancelled",
                        Order.created_at >= open_cutoff,
                    )
                )
            )
            or 0
        )
        if open_unpaid >= settings.max_open_unpaid_orders:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Слишком много неоплаченных заказов. Оплатите или отмените предыдущие в профиле.",
            )

    address_clean = payload.delivery_address.strip()
    if payload.delivery_method == "courier_yanino":
        address_clean = validate_and_normalize_yanino_address(address_clean)
    elif payload.delivery_method == "ozon_russia":
        address_clean = validate_ozon_city_address(address_clean)

    # Атомарное списание остатков со склада (защита от одновременной покупки последнего остатка)
    for line in quote.lines:
        res = await db.execute(
            update(Product)
            .where(Product.id == line.product_id, Product.stock_quantity >= line.quantity)
            .values(stock_quantity=Product.stock_quantity - line.quantity)
        )
        if res.rowcount != 1:
            await db.rollback()
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Товар «{line.product_name}» только что раскупили, обновите корзину",
            )

    is_ozon = payload.delivery_method == "ozon_russia"
    stored_address = (
        address_clean
        if payload.delivery_method in ("courier_yanino", "ozon_russia")
        else shop_cfg.pickup_address
    )

    order = Order(
        order_number="TEMP",
        user_id=user.id if user else None,
        customer_name=payload.customer_name.strip(),
        customer_phone=payload.customer_phone.strip(),
        delivery_method=payload.delivery_method,
        delivery_address=stored_address,
        comment=payload.comment.strip(),
        items_subtotal_rub=quote.items_subtotal_rub,
        packaging_total_rub=quote.packaging_total_rub,
        delivery_fee_rub=0 if is_ozon else quote.delivery_fee_rub,
        bonus_spent_rub=quote.bonus_spent_rub,
        total_payable_rub=quote.total_payable_rub,
        charity_amount_rub=quote.charity_amount_rub,
        bonus_earned_rub=quote.bonus_earned_rub,
        payment_status="awaiting_delivery_quote" if is_ozon else "pending",
        order_status="new",
    )
    db.add(order)
    await db.flush()

    order.order_number = f"H-{1000 + order.id}"

    for line in quote.lines:
        db.add(
            OrderItem(
                order_id=order.id,
                product_id=line.product_id,
                product_name_snapshot=line.product_name,
                unit_type=line.unit_type,
                quantity=line.quantity,
                unit_price_rub=line.unit_price_rub,
                packaging_type=line.packaging_type,
                packaging_price_rub=line.packaging_price_rub,
                line_total_rub=line.line_total_rub,
            )
        )

    if user is not None:
        user.phone = payload.customer_phone.strip()
        user.saved_cart_json = "[]"
        user.saved_cart_updated_at = None
        user.last_seen_at = datetime.now(timezone.utc)
        if quote.bonus_spent_rub > 0:
            bonus_res = await db.execute(
                update(User)
                .where(User.id == user.id, User.bonus_balance_rub >= quote.bonus_spent_rub)
                .values(bonus_balance_rub=User.bonus_balance_rub - quote.bonus_spent_rub)
            )
            if bonus_res.rowcount != 1:
                await db.rollback()
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Недостаточно бонусных баллов на счёте",
                )
            db.add(
                BonusLedger(
                    user_id=user.id,
                    order_id=order.id,
                    amount_rub=-quote.bonus_spent_rub,
                    reason=f"Списание баллов при оплате заказа #{order.order_number}",
                )
            )

        if payload.save_address and payload.delivery_method == "courier_yanino" and address_clean:
            existing_addr = await db.scalar(
                select(SavedAddress).where(
                    SavedAddress.user_id == user.id,
                    SavedAddress.address_line == address_clean,
                )
            )
            if existing_addr is None:
                db.add(
                    SavedAddress(
                        user_id=user.id,
                        address_line=address_clean,
                        comment=payload.comment.strip(),
                        is_default=True,
                    )
                )

    # Для Ozon Доставки единый счёт выставляется ПОСЛЕ того, как клиент выберет ПВЗ и продавец укажет цену пересылки
    if is_ozon:
        order.payment_url = None
    elif shop_cfg.payment_mode in ("tbank_test", "tbank_live"):
        await db.flush()
        loaded_for_receipt = await db.scalar(
            select(Order).options(selectinload(Order.items)).where(Order.id == order.id)
        )
        assert loaded_for_receipt is not None
        receipt_data = build_tbank_receipt(loaded_for_receipt, shop_cfg) if shop_cfg.tbank_send_receipt else None
        try:
            payment_info = await init_tbank_payment(
                order_number=order.order_number,
                amount_rub=order.total_payable_rub,
                description=f"Заказ OREXA #{order.order_number}",
                public_base_url=settings.get_live_webapp_url(),
                receipt=receipt_data,
            )
            order.tbank_payment_id = payment_info["payment_id"]
            order.payment_url = payment_info["payment_url"]
            order.payment_url_created_at = datetime.now(timezone.utc)
        except Exception as exc:
            await db.rollback()
            if isinstance(exc, (httpx.TimeoutException, httpx.TransportError)):
                reason = "Платёжный сервис Т-Банка сейчас недоступен. Заказ не создан, повторите через минуту."
                logger.error("Т-Банк недоступен при создании платежа %s: %r", order.order_number, exc)
            else:
                reason = f"Не удалось создать платёж в Т-Банке: {exc}" if str(exc) else "Не удалось создать платёж в Т-Банке"
            raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=reason) from exc
    else:
        order.payment_url = f"{settings.get_live_webapp_url()}/?demo_pay={order.order_number}"

    await db.commit()
    loaded = await db.scalar(
        select(Order).options(selectinload(Order.items), selectinload(Order.user)).where(Order.id == order.id)
    )
    assert loaded is not None

    if is_ozon:
        await _run_callbacks(on_ozon_quote_requested_callbacks, loaded)

    return loaded


async def set_ozon_delivery_fee_and_issue_invoice(
    db: AsyncSession,
    *,
    order_number: str,
    delivery_fee_rub: int,
) -> Order:
    """
    Выставляет единый счёт (товары + тара - баллы + доставка Ozon) в целых рублях
    и отправляет покупателю в Telegram или MAX одну кнопку оплаты Т-Банка с чеком 54-ФЗ.
    """
    if delivery_fee_rub < 0 or delivery_fee_rub > 50_000:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Стоимость доставки должна быть от 0 до 50 000 ₽",
        )

    order = await db.scalar(
        select(Order).options(selectinload(Order.items), selectinload(Order.user)).where(Order.order_number == order_number)
    )
    if order is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Заказ не найден")
    if order.delivery_method != "ozon_russia":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Расчёт доставки вручную применяется только для заказов Ozon Доставки",
        )
    if order.order_status == "cancelled" or order.payment_status in ("paid", "refunded", "cancelled"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Нельзя изменить стоимость доставки для оплаченного или отменённого заказа",
        )

    shop_cfg = await get_or_create_shop_settings(db)
    goods_total_rub = int(order.items_subtotal_rub) + int(order.packaging_total_rub)
    gross_total = goods_total_rub + int(delivery_fee_rub)
    total_payable_rub = max(10, gross_total - int(order.bonus_spent_rub))

    charity_amount_rub = 0
    if total_payable_rub > 0 and shop_cfg.charity_percent > 0:
        charity_amount_rub = max(1, (total_payable_rub * shop_cfg.charity_percent) // 100)
    bonus_earned_rub = (total_payable_rub * shop_cfg.bonus_cashback_percent) // 100

    now_utc = datetime.now(timezone.utc)
    order.delivery_fee_rub = int(delivery_fee_rub)
    order.total_payable_rub = total_payable_rub
    order.charity_amount_rub = charity_amount_rub
    order.bonus_earned_rub = bonus_earned_rub
    order.invoice_issued_at = now_utc

    if shop_cfg.payment_mode in ("tbank_test", "tbank_live"):
        # Не запускаем таймер платёжной сессии Т-Банка заранее (покупатель может спать или быть офлайн).
        # Живая сессия /v2/Init создаётся автоматически в момент клика покупателя по защищённой кнопке оплаты.
        order.payment_url = build_smart_order_pay_url(order.order_number)
        order.payment_url_created_at = None
    else:
        order.payment_url = f"{settings.get_live_webapp_url()}/?demo_pay={order.order_number}"

    order.payment_status = "pending"
    await db.commit()
    loaded = await _load_order_full(db, order_number)
    assert loaded is not None

    await _run_callbacks(on_ozon_invoice_ready_callbacks, loaded)
    return loaded


async def ensure_fresh_tbank_payment_url(db: AsyncSession, order_number: str) -> tuple[Order | None, str | None]:
    """
    Гарантирует живую платёжную ссылку для заказа:
    если предыдущая сессия Т-Банка ещё не создавалась (Ozon Доставка) или старше 15 минут,
    создаёт новую сессию /v2/Init с чеком 54-ФЗ на лету.
    """
    order = await _load_order_full(db, order_number)
    if order is None:
        return None, None
    if order.order_status == "cancelled" or order.payment_status != "pending":
        return order, None

    shop_cfg = await get_or_create_shop_settings(db)
    if shop_cfg.payment_mode not in ("tbank_test", "tbank_live"):
        demo_url = order.payment_url or f"{settings.get_live_webapp_url()}/?demo_pay={order.order_number}"
        return order, demo_url

    now_utc = datetime.now(timezone.utc)
    is_direct_bank_url = bool(
        order.payment_url
        and order.payment_url.startswith("https://")
        and "/api/orders/" not in order.payment_url
    )
    if (
        is_direct_bank_url
        and order.payment_url_created_at is not None
        and (now_utc - order.payment_url_created_at).total_seconds() < 900
    ):
        return order, order.payment_url

    receipt_data = build_tbank_receipt(order, shop_cfg) if shop_cfg.tbank_send_receipt else None
    attempt_order_id = (
        order.order_number
        if not order.tbank_payment_id
        else f"{order.order_number}-R{int(now_utc.timestamp())}_{secrets.randbelow(900) + 100}"
    )
    desc = (
        f"Заказ OREXA #{order.order_number} (с доставкой Ozon)"
        if order.delivery_method == "ozon_russia"
        else f"Заказ OREXA #{order.order_number}"
    )
    payment_info = await init_tbank_payment(
        order_number=attempt_order_id,
        amount_rub=order.total_payable_rub,
        description=desc,
        public_base_url=settings.get_live_webapp_url(),
        receipt=receipt_data,
    )
    order.tbank_payment_id = payment_info["payment_id"]
    order.payment_url = payment_info["payment_url"]
    order.payment_url_created_at = now_utc
    await db.commit()
    return order, order.payment_url


class PaymentRejectedError(Exception):
    """Оплата пришла по заказу, который нельзя подтвердить автоматически (уже отменён или неверная сумма)."""

    def __init__(self, order_number: str, reason: str) -> None:
        super().__init__(reason)
        self.order_number = order_number
        self.reason = reason


async def _run_callbacks(callbacks: list[OrderStatusCallback], order: Order) -> None:
    """Сбой уведомления (Telegram, PDF) не должен ломать уже сохранённую оплату/статус и ответ вебхуку банка."""
    for cb in callbacks:
        try:
            await cb(order)
        except Exception:
            logger.exception("Ошибка уведомления по заказу %s", order.order_number)


async def _load_order_full(db: AsyncSession, order_number: str) -> Order | None:
    return await db.scalar(
        select(Order).options(selectinload(Order.items), selectinload(Order.user)).where(Order.order_number == order_number)
    )


def _format_kopecks(kopecks: int) -> str:
    return f"{kopecks // 100} ₽ {kopecks % 100:02d} коп."


async def mark_order_paid(
    db: AsyncSession,
    order_number: str,
    *,
    paid_amount_kopecks: int | None = None,
) -> Order:
    """
    Идемпотентное подтверждение оплаты заказа:
    начисляет кэшбэк баллами, фиксирует вклад в благотворительность,
    начисляет реферальный бонус пригласившему другу (при первой оплате) и вызывает уведомления бота.
    Статус «оплачен» ставится одним атомарным UPDATE, поэтому два одновременных подтверждения
    (повтор вебхука, двойной клик) не начислят кэшбэк дважды, а оплата отменённого заказа не проходит молча.
    """
    order = await db.scalar(
        select(Order).options(selectinload(Order.items)).where(Order.order_number == order_number)
    )
    if order is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Заказ не найден")

    if order.payment_status == "paid":
        return order

    if paid_amount_kopecks is not None and paid_amount_kopecks != order.total_payable_rub * 100:
        raise PaymentRejectedError(
            order.order_number,
            f"сумма платежа {_format_kopecks(paid_amount_kopecks)} не совпадает с суммой заказа "
            f"{_format_kopecks(order.total_payable_rub * 100)}",
        )

    claim = await db.execute(
        update(Order)
        .where(
            Order.id == order.id,
            Order.payment_status == "pending",
            Order.order_status != "cancelled",
        )
        .values(payment_status="paid", paid_at=datetime.now(timezone.utc))
    )
    if claim.rowcount != 1:
        await db.rollback()
        fresh = await _load_order_full(db, order_number)
        if fresh is not None and fresh.payment_status == "paid":
            return fresh
        raise PaymentRejectedError(order_number, "заказ уже отменён, но деньги от покупателя поступили")

    shop_cfg = await get_or_create_shop_settings(db)

    # Повышаем популярность купленных товаров (атомарно, без потери одновременных покупок)
    for it in order.items:
        if it.product_id is not None:
            await db.execute(
                update(Product)
                .where(Product.id == it.product_id)
                .values(popularity_score=Product.popularity_score + 1)
            )

    buyer: User | None = None
    if order.user_id is not None:
        buyer = await db.get(User, order.user_id)
        if buyer is not None:
            await db.execute(
                update(User)
                .where(User.id == buyer.id)
                .values(
                    charity_total_rub=User.charity_total_rub + order.charity_amount_rub,
                    bonus_balance_rub=User.bonus_balance_rub + order.bonus_earned_rub,
                )
            )
            if order.bonus_earned_rub > 0:
                db.add(
                    BonusLedger(
                        user_id=buyer.id,
                        order_id=order.id,
                        amount_rub=order.bonus_earned_rub,
                        reason=f"Кэшбэк с заказа #{order.order_number}",
                    )
                )

            if buyer.referred_by_user_id and not buyer.referral_reward_granted:
                inviter = await db.get(User, buyer.referred_by_user_id)
                if inviter is not None and shop_cfg.referral_inviter_bonus_rub > 0:
                    grant = await db.execute(
                        update(User)
                        .where(User.id == buyer.id, User.referral_reward_granted.is_(False))
                        .values(referral_reward_granted=True)
                    )
                    if grant.rowcount == 1:
                        await db.execute(
                            update(User)
                            .where(User.id == inviter.id)
                            .values(bonus_balance_rub=User.bonus_balance_rub + shop_cfg.referral_inviter_bonus_rub)
                        )
                        db.add(
                            BonusLedger(
                                user_id=inviter.id,
                                order_id=order.id,
                                amount_rub=shop_cfg.referral_inviter_bonus_rub,
                                reason=f"Бонус за приглашённого друга (заказ #{order.order_number})",
                            )
                        )

    await db.commit()
    if buyer is not None:
        await db.refresh(buyer)
    await db.refresh(order)
    loaded = await _load_order_full(db, order_number)
    assert loaded is not None

    await _run_callbacks(on_order_paid_callbacks, loaded)
    return loaded


async def cancel_order(db: AsyncSession, order_number: str, notify: bool = True) -> Order:
    """
    Идемпотентная отмена заказа:
    - возвращает зарезервированные граммы/штуки обратно на склад;
    - возвращает покупателю списанные при оформлении баллы;
    - если заказ уже был оплачен, аккуратно откатывает начисленный кэшбэк и счётчик благотворительности.
    Переход в «отменён» занимается одним атомарным UPDATE: две одновременные отмены
    (двойной клик, вебхук банка + кнопка) не вернут остаток и баллы дважды.
    Внимание: деньги в Т-Банке автоматически не возвращаются, возврат делает владелец в кабинете банка.
    """
    order: Order | None = None
    for _attempt in range(3):
        order = await db.scalar(
            select(Order).options(selectinload(Order.items)).where(Order.order_number == order_number)
        )
        if order is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Заказ не найден")

        if order.order_status == "cancelled":
            return order

        was_paid = order.payment_status == "paid"
        claim = await db.execute(
            update(Order)
            .where(
                Order.id == order.id,
                Order.order_status != "cancelled",
                Order.payment_status == order.payment_status,
            )
            .values(
                order_status="cancelled",
                payment_status="refunded" if was_paid else "cancelled",
            )
        )
        if claim.rowcount == 1:
            break
        await db.rollback()
    else:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Заказ в этот момент изменяется, повторите действие через секунду",
        )

    assert order is not None

    # 1. Возврат остатков на склад
    for it in order.items:
        if it.product_id is not None:
            await db.execute(
                update(Product)
                .where(Product.id == it.product_id)
                .values(stock_quantity=Product.stock_quantity + it.quantity)
            )

    # 2. Возврат списанных баллов и откат кэшбэка при возврате оплаченного заказа
    if order.user_id is not None:
        buyer = await db.get(User, order.user_id)
        if buyer is not None:
            if order.bonus_spent_rub > 0:
                await db.execute(
                    update(User)
                    .where(User.id == buyer.id)
                    .values(bonus_balance_rub=User.bonus_balance_rub + order.bonus_spent_rub)
                )
                db.add(
                    BonusLedger(
                        user_id=buyer.id,
                        order_id=order.id,
                        amount_rub=order.bonus_spent_rub,
                        reason=f"Возврат списанных баллов (отмена заказа #{order.order_number})",
                    )
                )
            if was_paid:
                await db.execute(
                    update(User)
                    .where(User.id == buyer.id)
                    .values(
                        charity_total_rub=case(
                            (User.charity_total_rub - order.charity_amount_rub < 0, 0),
                            else_=User.charity_total_rub - order.charity_amount_rub,
                        ),
                        bonus_balance_rub=case(
                            (User.bonus_balance_rub - order.bonus_earned_rub < 0, 0),
                            else_=User.bonus_balance_rub - order.bonus_earned_rub,
                        ),
                    )
                )
                if order.bonus_earned_rub > 0:
                    db.add(
                        BonusLedger(
                            user_id=buyer.id,
                            order_id=order.id,
                            amount_rub=-order.bonus_earned_rub,
                            reason=f"Списание кэшбэка при возврате заказа #{order.order_number}",
                        )
                    )

    await db.commit()
    loaded = await _load_order_full(db, order_number)
    assert loaded is not None

    # 3. Если заказ уже был реально оплачен через Т-Банк — автоматически вызываем /v2/Cancel и уведомляем владельца
    if was_paid:
        shop_cfg = await get_or_create_shop_settings(db)
        if shop_cfg.payment_mode in ("tbank_test", "tbank_live") and loaded.tbank_payment_id:
            refund_ok = False
            refund_note = ""
            try:
                receipt_data = build_tbank_receipt(loaded, shop_cfg) if shop_cfg.tbank_send_receipt else None
                res = await cancel_tbank_payment(payment_id=loaded.tbank_payment_id, receipt=receipt_data)
                refund_ok = True
                raw_bank_st = str(res.get("status") or "REFUNDED").upper()
                bank_st_ru = {
                    "REFUNDED": "деньги возвращены покупателю",
                    "PARTIAL_REFUNDED": "частичный возврат выполнен",
                    "REVERSED": "холд отменён банком, средства разблокированы",
                    "CANCELED": "платёж отменён в банке",
                }.get(raw_bank_st, f"статус банка: {raw_bank_st}")
                refund_note = f"Статус Т-Банка: {bank_st_ru}"
            except Exception as exc:
                logger.error("Ошибка автовозврата Т-Банка для заказа %s: %s", order_number, exc)
                refund_note = str(exc)

            for rcb in on_order_refund_alert_callbacks:
                try:
                    await rcb(loaded, refund_ok, refund_note)
                except Exception:
                    logger.exception("Ошибка уведомления о возврате по заказу %s", order_number)

    if notify:
        await _run_callbacks(on_order_status_callbacks, loaded)

    return loaded


async def expire_stale_unpaid_orders(db: AsyncSession, limit: int = 100) -> int:
    """Отменяет неоплаченные заказы старше TTL и возвращает остаток на склад (для Ozon Доставки бронь 24 ч)."""
    now_utc = datetime.now(timezone.utc)
    regular_cutoff = now_utc - timedelta(minutes=settings.unpaid_order_ttl_minutes)
    ozon_cutoff = now_utc - timedelta(
        minutes=0 if settings.unpaid_order_ttl_minutes == 0 else settings.ozon_unpaid_ttl_minutes
    )
    from sqlalchemy import or_

    numbers = (
        await db.scalars(
            select(Order.order_number)
            .where(
                Order.order_status != "cancelled",
                or_(
                    (Order.delivery_method != "ozon_russia")
                    & (Order.payment_status == "pending")
                    & (Order.created_at < regular_cutoff),
                    (Order.delivery_method == "ozon_russia")
                    & (Order.payment_status.in_(["awaiting_delivery_quote", "pending"]))
                    & (func.coalesce(Order.invoice_issued_at, Order.created_at) < ozon_cutoff),
                ),
            )
            .limit(limit)
        )
    ).all()
    cancelled = 0
    for number in numbers:
        try:
            await cancel_order(db=db, order_number=number, notify=True)
            cancelled += 1
        except Exception:
            logger.exception("Не удалось отменить просроченный заказ %s", number)
            await db.rollback()
    return cancelled


async def update_order_status(db: AsyncSession, order_number: str, new_status: str) -> Order:
    if new_status not in VALID_ORDER_STATUSES:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Недопустимый статус заказа")

    if new_status == "cancelled":
        return await cancel_order(db=db, order_number=order_number, notify=True)

    order = await db.scalar(
        select(Order).options(selectinload(Order.items)).where(Order.order_number == order_number)
    )
    if order is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Заказ не найден")

    if order.order_status == "cancelled":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Отменённый заказ нельзя перевести в другой статус",
        )

    if order.order_status == new_status:
        return order

    order.order_status = new_status
    await db.commit()
    loaded = await db.scalar(
        select(Order).options(selectinload(Order.items), selectinload(Order.user)).where(Order.id == order.id)
    )
    assert loaded is not None

    await _run_callbacks(on_order_status_callbacks, loaded)

    return loaded


async def update_order_buyer_contacts(
    db: AsyncSession,
    *,
    order_number: str,
    user: User,
    payload: UpdateOrderContactRequest,
) -> Order:
    """
    Позволяет покупателю самостоятельно исправить ошибку в номере телефона, адресе или комментарии,
    пока заказ ещё не передан курьеру (статусы 'new' или 'assembling'), и уведомляет продавца.
    """
    order = await db.scalar(
        select(Order)
        .options(selectinload(Order.items), selectinload(Order.user))
        .where(Order.order_number == order_number, Order.user_id == user.id)
    )
    if order is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Заказ не найден")

    if order.payment_status == "paid":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="После оплаты данные заказа защищены от изменений — напишите в поддержку в боте для уточнения",
        )

    if order.order_status != "new":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Заказ уже в работе — напишите в поддержку в боте для уточнения",
        )

    if order.delivery_method == "ozon_russia" and order.payment_status != "awaiting_delivery_quote":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                "Счёт с доставкой Ozon уже рассчитан на указанный город и номер. "
                "Чтобы поменять город или номер — отмените этот заказ кнопкой «Отменить» и оформите заново."
            ),
        )

    order.customer_name = payload.customer_name.strip()
    order.customer_phone = payload.customer_phone.strip()
    user.phone = order.customer_phone
    if order.delivery_method == "courier_yanino":
        order.delivery_address = validate_and_normalize_yanino_address(payload.delivery_address)
    elif order.delivery_method == "ozon_russia":
        order.delivery_address = validate_ozon_city_address(payload.delivery_address)
    order.comment = payload.comment.strip()

    await db.commit()
    loaded = await db.scalar(
        select(Order).options(selectinload(Order.items), selectinload(Order.user)).where(Order.id == order.id)
    )
    assert loaded is not None

    await _run_callbacks(on_order_contact_updated_callbacks, loaded)

    return loaded


async def _resolve_inviter_from_ref(
    db: AsyncSession,
    *,
    raw_ref: str | None,
    exclude_tg_id: int | None = None,
    exclude_max_user_id: int | None = None,
) -> User | None:
    val = (raw_ref or "").strip()
    if not val:
        return None
    if val.startswith("ref_max_"):
        digits = val[len("ref_max_") :]
        if digits.isascii() and digits.isdigit() and len(digits) <= 15:
            mid = int(digits)
            if exclude_max_user_id and mid == exclude_max_user_id:
                return None
            return await db.scalar(select(User).where(User.max_user_id == mid))
        return None
    tg_ref = parse_ref_tg_id(val)
    if tg_ref is not None:
        if exclude_tg_id and tg_ref == exclude_tg_id:
            return None
        return await db.scalar(select(User).where(User.tg_id == tg_ref))
    return None


async def get_or_register_tg_user(
    db: AsyncSession,
    *,
    tg_id: int,
    first_name: str = "",
    username: str | None = None,
    ref_inviter_tg_id: int | None = None,
    raw_ref_param: str | None = None,
) -> tuple[User, int]:
    """
    Находит или создаёт пользователя Telegram (и обновляет last_seen_at не чаще раза в минуту).
    Возвращает (user, начисленный_приветственный_бонус).
    """
    now = datetime.now(timezone.utc)
    user = await db.scalar(select(User).where(User.tg_id == tg_id))
    if user is not None:
        changed = False
        if username and user.username != username:
            user.username = username
            changed = True
        if first_name and user.first_name != first_name:
            user.first_name = first_name
            changed = True
        if user.last_seen_at is None or (now - user.last_seen_at).total_seconds() >= 60:
            user.last_seen_at = now
            changed = True
        if changed:
            await db.commit()
        return user, 0

    shop_cfg = await get_or_create_shop_settings(db)
    inviter: User | None = None
    if ref_inviter_tg_id and ref_inviter_tg_id != tg_id:
        inviter = await db.scalar(select(User).where(User.tg_id == ref_inviter_tg_id))
    elif raw_ref_param:
        inviter = await _resolve_inviter_from_ref(db, raw_ref=raw_ref_param, exclude_tg_id=tg_id)

    welcome_bonus = shop_cfg.referral_friend_bonus_rub if inviter is not None else 0
    user = User(
        tg_id=tg_id,
        platform="telegram",
        username=username,
        first_name=first_name,
        referred_by_user_id=inviter.id if inviter is not None else None,
        bonus_balance_rub=welcome_bonus,
        last_seen_at=now,
    )
    db.add(user)
    try:
        await db.flush()
    except IntegrityError:
        await db.rollback()
        existing = await db.scalar(select(User).where(User.tg_id == tg_id))
        if existing is None:
            raise
        return existing, 0

    if welcome_bonus > 0:
        db.add(
            BonusLedger(
                user_id=user.id,
                order_id=None,
                amount_rub=welcome_bonus,
                reason="Приветственные баллы по приглашению друга",
            )
        )

    await db.commit()
    await db.refresh(user)
    return user, welcome_bonus


async def get_or_register_max_user(
    db: AsyncSession,
    *,
    max_user_id: int,
    first_name: str = "",
    username: str | None = None,
    raw_ref_param: str | None = None,
) -> tuple[User, int]:
    """
    Находит или создаёт покупателя из мессенджера MAX в единой таблице users.
    В поле tg_id записывается отрицательный ключ (-max_user_id), чтобы исключить пересечение с Telegram ID.
    """
    now = datetime.now(timezone.utc)
    synthetic_tg_id = -abs(int(max_user_id))
    user = await db.scalar(
        select(User).where((User.max_user_id == max_user_id) | (User.tg_id == synthetic_tg_id))
    )
    if user is not None:
        changed = False
        if user.platform != "max":
            user.platform = "max"
            changed = True
        if user.max_user_id != max_user_id:
            user.max_user_id = max_user_id
            changed = True
        if username and user.username != username:
            user.username = username
            changed = True
        if first_name and user.first_name != first_name:
            user.first_name = first_name
            changed = True
        if user.last_seen_at is None or (now - user.last_seen_at).total_seconds() >= 60:
            user.last_seen_at = now
            changed = True
        if changed:
            await db.commit()
        return user, 0

    shop_cfg = await get_or_create_shop_settings(db)
    inviter = await _resolve_inviter_from_ref(
        db,
        raw_ref=raw_ref_param,
        exclude_max_user_id=max_user_id,
    )
    welcome_bonus = shop_cfg.referral_friend_bonus_rub if inviter is not None else 0
    user = User(
        tg_id=synthetic_tg_id,
        platform="max",
        max_user_id=max_user_id,
        username=username,
        first_name=first_name,
        referred_by_user_id=inviter.id if inviter is not None else None,
        bonus_balance_rub=welcome_bonus,
        last_seen_at=now,
    )
    db.add(user)
    try:
        await db.flush()
    except IntegrityError:
        await db.rollback()
        existing = await db.scalar(
            select(User).where((User.max_user_id == max_user_id) | (User.tg_id == synthetic_tg_id))
        )
        if existing is None:
            raise
        return existing, 0

    if welcome_bonus > 0:
        db.add(
            BonusLedger(
                user_id=user.id,
                order_id=None,
                amount_rub=welcome_bonus,
                reason="Приветственные баллы по приглашению друга",
            )
        )

    await db.commit()
    await db.refresh(user)
    return user, welcome_bonus
