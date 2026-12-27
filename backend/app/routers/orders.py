import html
import logging
import re
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Response, status
from fastapi.responses import HTMLResponse, PlainTextResponse, RedirectResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.bot.runner import alert_admins
from app.config import settings
from app.database import get_db
from app.models import Order, User
from app.routers.settings import get_or_create_shop_settings
from app.schemas import CartQuoteOut, CartQuoteRequest, CreateOrderRequest, OrderItemOut, OrderOut
from app.security import require_admin, verify_max_init_data, verify_telegram_init_data
from app.services.label_pdf import calc_order_total_weight_grams, generate_order_label_pdf
from app.services.order_service import (
    PaymentRejectedError,
    build_smart_order_pay_url,
    cancel_order,
    create_order,
    ensure_fresh_tbank_payment_url,
    get_or_register_max_user,
    get_or_register_tg_user,
    mark_order_paid,
    parse_ref_tg_id,
    quote_cart,
    verify_order_pay_sig,
)
from app.services.tbank import verify_tbank_webhook_token

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api", tags=["orders"])


async def resolve_buyer_user(
    db: AsyncSession = Depends(get_db),
    x_telegram_init_data: str | None = Header(default=None),
    x_max_init_data: str | None = Header(default=None),
) -> User | None:
    """
    Определяет покупателя по криптографической подписи Telegram WebApp или MAX Bridge.
    В режиме локальной разработки на Mac (APP_ENV=development) при отсутствии заголовков
    позволяет тестировать корзину через браузер, но в production подпись обязательна.
    """
    if x_telegram_init_data and x_telegram_init_data.strip():
        verified = verify_telegram_init_data(x_telegram_init_data)
        tg_user = verified["user"]
        tg_id = int(tg_user["id"])
        raw_start = str(verified.get("start_param") or "")
        ref_tg_id = parse_ref_tg_id(raw_start)
        user, _ = await get_or_register_tg_user(
            db,
            tg_id=tg_id,
            first_name=str(tg_user.get("first_name") or ""),
            username=tg_user.get("username"),
            ref_inviter_tg_id=ref_tg_id,
            raw_ref_param=raw_start,
        )
        return user

    if x_max_init_data and x_max_init_data.strip():
        verified_max = verify_max_init_data(x_max_init_data)
        max_user = verified_max["user"]
        max_uid = int(max_user["id"])
        raw_start = str(verified_max.get("start_param") or "")
        user, _ = await get_or_register_max_user(
            db,
            max_user_id=max_uid,
            first_name=str(max_user.get("first_name") or max_user.get("name") or ""),
            username=max_user.get("username"),
            raw_ref_param=raw_start,
        )
        return user

    if settings.app_env == "production":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Откройте магазин внутри Telegram или MAX для оформления заказа",
        )

    # Локальный профиль разработчика для полноценной проверки корзины и кабинета в браузере на Mac
    dev_user, _ = await get_or_register_tg_user(
        db,
        tg_id=900000001,
        first_name="Покупатель",
        username="local_buyer",
    )
    return dev_user


async def resolve_optional_buyer_user(
    db: AsyncSession = Depends(get_db),
    x_telegram_init_data: str | None = Header(default=None),
    x_max_init_data: str | None = Header(default=None),
) -> User | None:
    """Мягкое определение покупателя для предварительного расчёта корзины (в обычном браузере работает без 401)."""
    if (x_telegram_init_data and x_telegram_init_data.strip()) or (x_max_init_data and x_max_init_data.strip()):
        return await resolve_buyer_user(db=db, x_telegram_init_data=x_telegram_init_data, x_max_init_data=x_max_init_data)
    if settings.app_env == "production":
        return None
    return await resolve_buyer_user(db=db, x_telegram_init_data=None, x_max_init_data=None)


def _order_to_out(order: Order) -> OrderOut:
    buyer_user = order.__dict__.get("user")
    buyer_platform = getattr(buyer_user, "platform", "telegram") if buyer_user is not None else "telegram"
    buyer_tg_id = (
        buyer_user.tg_id
        if (buyer_user is not None and buyer_user.tg_id > 0)
        else None
    )
    buyer_max_id = getattr(buyer_user, "max_user_id", None) if buyer_user is not None else None

    out_pay_url = order.payment_url
    if (
        order.payment_status == "pending"
        and order.order_status != "cancelled"
        and out_pay_url
        and "demo_pay=" not in out_pay_url
    ):
        out_pay_url = build_smart_order_pay_url(order.order_number)

    return OrderOut(
        id=order.id,
        order_number=order.order_number,
        customer_name=order.customer_name,
        customer_phone=order.customer_phone,
        delivery_method=order.delivery_method,
        delivery_address=order.delivery_address,
        comment=order.comment,
        items_subtotal_rub=order.items_subtotal_rub,
        packaging_total_rub=order.packaging_total_rub,
        delivery_fee_rub=order.delivery_fee_rub,
        bonus_spent_rub=order.bonus_spent_rub,
        total_payable_rub=order.total_payable_rub,
        charity_amount_rub=order.charity_amount_rub,
        bonus_earned_rub=order.bonus_earned_rub,
        payment_status=order.payment_status,
        order_status=order.order_status,
        payment_url=out_pay_url,
        tbank_payment_id=order.tbank_payment_id,
        created_at=order.created_at,
        paid_at=order.paid_at,
        total_weight_grams=calc_order_total_weight_grams(list(order.items)),
        buyer_platform=buyer_platform,
        buyer_tg_id=buyer_tg_id,
        buyer_max_user_id=buyer_max_id,
        buyer_tg_username=buyer_user.username if buyer_user is not None else None,
        items=[
            OrderItemOut(
                id=it.id,
                product_id=it.product_id,
                product_name_snapshot=it.product_name_snapshot,
                unit_type=it.unit_type,
                quantity=it.quantity,
                unit_price_rub=it.unit_price_rub,
                packaging_type=it.packaging_type,
                packaging_price_rub=it.packaging_price_rub,
                line_total_rub=it.line_total_rub,
            )
            for it in order.items
        ],
    )


@router.post("/cart/quote", response_model=CartQuoteOut)
async def calculate_cart_quote(
    payload: CartQuoteRequest,
    db: AsyncSession = Depends(get_db),
    user: User | None = Depends(resolve_optional_buyer_user),
) -> CartQuoteOut:
    quote, _, _ = await quote_cart(
        db=db,
        items=payload.items,
        delivery_method=payload.delivery_method,
        use_bonuses=payload.use_bonuses,
        user=user,
    )
    return quote


@router.post("/orders", response_model=OrderOut, status_code=status.HTTP_201_CREATED)
async def create_new_order(
    payload: CreateOrderRequest,
    db: AsyncSession = Depends(get_db),
    user: User | None = Depends(resolve_buyer_user),
) -> OrderOut:
    order = await create_order(db=db, payload=payload, user=user)
    return _order_to_out(order)


@router.get("/orders/{order_number}", response_model=OrderOut)
async def get_order_by_number(
    order_number: str,
    db: AsyncSession = Depends(get_db),
    user: User | None = Depends(resolve_buyer_user),
) -> OrderOut:
    order = await db.scalar(
        select(Order).options(selectinload(Order.items)).where(Order.order_number == order_number)
    )
    if order is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Заказ не найден")

    # Защита от просмотра чужого заказа. Заказ без владельца (аккаунт удалён) не показываем никому:
    # номера идут подряд (H-1001, H-1002...), иначе чужие имена, телефоны и адреса можно перебрать.
    if user is None or order.user_id is None or order.user_id != user.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Нет доступа к чужому заказу")

    return _order_to_out(order)


def _render_pay_status_html(
    title: str,
    subtitle: str,
    tg_url: str,
    max_url: str,
    *,
    prefer_max: bool = False,
) -> str:
    first_url, first_lbl = (
        (max_url, "Открыть магазин в MAX") if prefer_max else (tg_url, "Открыть магазин в Telegram")
    )
    second_url, second_lbl = (
        (tg_url, "Открыть магазин в Telegram") if prefer_max else (max_url, "Открыть магазин в MAX")
    )
    return (
        "<!doctype html><html lang='ru'><head><meta charset='utf-8'/>"
        "<meta name='viewport' content='width=device-width,initial-scale=1'/>"
        f"<title>{html.escape(title)} · OREXA</title></head>"
        "<body style='margin:0;background:#F7F6F4;font-family:-apple-system,BlinkMacSystemFont,Segoe UI,Roboto,sans-serif;"
        "display:flex;align-items:center;justify-content:center;min-height:100dvh;padding:16px;box-sizing:border-box;'>"
        "<div style='max-width:400px;width:100%;background:#fff;border-radius:24px;padding:24px;text-align:center;"
        "box-shadow:0 2px 12px rgba(0,0,0,0.05);'>"
        f"<h1 style='font-size:18px;margin:0 0 8px;color:#18181b;'>{html.escape(title)}</h1>"
        f"<p style='font-size:13px;line-height:1.5;color:#71717a;margin:0 0 20px;'>{html.escape(subtitle)}</p>"
        f"<a href='{html.escape(first_url)}' style='display:block;padding:12px 16px;border-radius:14px;background:#FD4A01;"
        f"color:#fff;text-decoration:none;font-size:13px;font-weight:600;margin-bottom:8px;'>{html.escape(first_lbl)}</a>"
        f"<a href='{html.escape(second_url)}' style='display:block;padding:12px 16px;border-radius:14px;background:#F7F6F4;"
        f"color:#18181b;text-decoration:none;font-size:13px;font-weight:600;'>{html.escape(second_lbl)}</a>"
        "</div></body></html>"
    )


@router.get("/orders/{order_number}/payment-return", response_class=HTMLResponse)
async def handle_tbank_browser_return(
    order_number: str,
    result: str = Query(default="success"),
    db: AsyncSession = Depends(get_db),
) -> HTMLResponse:
    """
    Чистый экран возврата покупателя после оплаты в браузере Т-Банка:
    показывает понятный статус («Оплата принята» / «Оплата не завершена»)
    и сразу переводит покупателя обратно в его мессенджер (Telegram или MAX).
    """
    clean_num = re.sub(r"-R[0-9_]+$", "", (order_number or "").strip())
    order = await db.scalar(
        select(Order).options(selectinload(Order.user)).where(Order.order_number == clean_num)
    )
    shop_cfg = await get_or_create_shop_settings(db)

    bot_uname = (settings.bot_username or "orexa_shop_bot").lstrip("@")
    tg_web_url = f"https://t.me/{bot_uname}"
    tg_deep_url = f"tg://resolve?domain={bot_uname}"
    max_url = shop_cfg.max_bot_url or "https://max.ru/orexa_max_bot"

    is_max_buyer = bool(order and order.user and order.user.platform == "max")
    primary_url = max_url if is_max_buyer else tg_web_url
    primary_label = "Вернуться в MAX (OREXA)" if is_max_buyer else "Вернуться в Telegram (@orexa_shop_bot)"
    secondary_url = tg_web_url if is_max_buyer else max_url
    secondary_label = "Открыть в Telegram" if is_max_buyer else "Открыть в MAX"

    is_success = result.lower() != "fail"
    if order and order.payment_status == "paid":
        is_success = True

    disp_num = html.escape(order.order_number if order else clean_num)
    if is_success:
        badge_bg = "#ECFDF5"
        badge_fg = "#059669"
        icon_char = "✓"
        title = f"Оплата по заказу #{disp_num} принята!"
        subtitle = (
            "Спасибо за покупку в OREXA. Электронный чек и статус сборки уже отправлены вам в чат бота. "
            "Эту вкладку браузера можно закрыть."
        )
        retry_html = ""
        auto_bounce_js = (
            f"<script>setTimeout(function(){{window.location.href={tg_deep_url!r};}}, 900);</script>"
            if not is_max_buyer
            else ""
        )
    else:
        badge_bg = "#FEF2F2"
        badge_fg = "#DC2626"
        icon_char = "!"
        title = f"Оплата заказа #{disp_num} не завершена"
        subtitle = (
            "Деньги не были списаны. Вы можете попробовать оплатить снова по СБП или другой картой, "
            "либо вернуться в чат магазина."
        )
        retry_link = build_smart_order_pay_url(order.order_number) if (order and order.payment_status == "pending" and order.order_status != "cancelled") else ""
        retry_html = (
            f"<a href='{html.escape(retry_link)}' style='display:block;padding:13px 16px;border-radius:14px;"
            "background:#FD4A01;color:#fff;text-decoration:none;font-size:14px;font-weight:700;margin-bottom:10px;'>"
            "Попробовать оплатить снова</a>"
            if retry_link
            else ""
        )
        auto_bounce_js = ""

    primary_bg = "#FD4A01" if is_success else "#18181B"
    page_html = (
        "<!doctype html><html lang='ru'><head><meta charset='utf-8'/>"
        "<meta name='viewport' content='width=device-width,initial-scale=1'/>"
        f"<title>{title} · OREXA</title></head>"
        "<body style='margin:0;background:#F7F6F4;font-family:-apple-system,BlinkMacSystemFont,Segoe UI,Roboto,sans-serif;"
        "display:flex;align-items:center;justify-content:center;min-height:100dvh;padding:16px;box-sizing:border-box;'>"
        "<div style='max-width:410px;width:100%;background:#fff;border-radius:26px;padding:28px 22px;text-align:center;"
        "box-shadow:0 4px 20px rgba(0,0,0,0.06);'>"
        f"<div style='width:56px;height:56px;border-radius:18px;background:{badge_bg};color:{badge_fg};"
        "font-size:28px;font-weight:800;display:flex;align-items:center;justify-content:center;margin:0 auto 16px;'>"
        f"{icon_char}</div>"
        f"<h1 style='font-size:19px;line-height:1.3;margin:0 0 10px;color:#18181b;'>{title}</h1>"
        f"<p style='font-size:13px;line-height:1.55;color:#71717a;margin:0 0 22px;'>{subtitle}</p>"
        f"{retry_html}"
        f"<a href='{html.escape(primary_url)}' style='display:block;padding:13px 16px;border-radius:14px;"
        f"background:{primary_bg};color:#fff;text-decoration:none;font-size:14px;font-weight:700;margin-bottom:10px;'>"
        f"{html.escape(primary_label)}</a>"
        f"<a href='{html.escape(secondary_url)}' style='display:block;padding:11px 16px;border-radius:14px;"
        "background:#F7F6F4;color:#52525b;text-decoration:none;font-size:12px;font-weight:600;'>"
        f"{html.escape(secondary_label)}</a>"
        f"{auto_bounce_js}"
        "</div></body></html>"
    )
    return HTMLResponse(page_html)


@router.get("/orders/{order_number}/pay", response_model=None)
async def redirect_to_order_payment(
    order_number: str,
    sig: str = Query(default=""),
    db: AsyncSession = Depends(get_db),
) -> Response:
    if not verify_order_pay_sig(order_number, sig):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Недействительная ссылка на оплату")

    shop_cfg = await get_or_create_shop_settings(db)
    tg_url = f"https://t.me/{(settings.bot_username or 'orexa_shop_bot').lstrip('@')}"
    max_url = shop_cfg.max_bot_url or "https://max.ru/orexa_max_bot"

    try:
        order, target_url = await ensure_fresh_tbank_payment_url(db, order_number)
    except Exception as exc:
        logger.error("Не удалось обновить платёжную ссылку Т-Банка для %s: %s", order_number, exc)
        return HTMLResponse(
            _render_pay_status_html(
                "Сервис оплаты временно недоступен",
                "Не удалось открыть платёжную страницу банка. Подождите минуту и нажмите кнопку оплаты ещё раз.",
                tg_url,
                max_url,
            ),
            status_code=502,
        )

    if order is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Заказ не найден")

    if target_url:
        return RedirectResponse(url=target_url, status_code=status.HTTP_302_FOUND)

    is_max_ord = bool(order.user and order.user.platform == "max")
    if order.payment_status == "paid":
        return HTMLResponse(
            _render_pay_status_html(
                f"Заказ #{order.order_number} уже оплачен",
                "Оплата успешно получена, заказ передан на сборку.",
                tg_url,
                max_url,
                prefer_max=is_max_ord,
            )
        )

    return HTMLResponse(
        _render_pay_status_html(
            f"Срок оплаты заказа #{order.order_number} истёк",
            "Откройте профиль магазина и нажмите «Повторить заказ» в 1 клик.",
            tg_url,
            max_url,
            prefer_max=is_max_ord,
        )
    )


@router.post("/payments/tbank/webhook", response_class=PlainTextResponse)
async def tbank_payment_webhook(
    payload: dict[str, Any],
    db: AsyncSession = Depends(get_db),
) -> PlainTextResponse:
    if not verify_tbank_webhook_token(payload):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Invalid Token signature")

    raw_order_number = str(payload.get("OrderId") or "")
    order_number = re.sub(r"-R[0-9_]+$", "", raw_order_number)
    tx_status = str(payload.get("Status") or "")

    if not order_number:
        return PlainTextResponse("OK", status_code=200)

    existing_ord = await db.scalar(select(Order).where(Order.order_number == order_number))
    if existing_ord is None:
        logger.info("Вебхук Т-Банка для внешнего платежа %s (status=%s) принят без изменений БД", raw_order_number, tx_status)
        return PlainTextResponse("OK", status_code=200)

    if tx_status == "CONFIRMED":
        raw_amount = str(payload.get("Amount") or "")
        paid_kopecks = int(raw_amount) if raw_amount.isascii() and raw_amount.isdigit() else None
        try:
            await mark_order_paid(db=db, order_number=order_number, paid_amount_kopecks=paid_kopecks)
        except PaymentRejectedError as exc:
            # Банку отвечаем 200, чтобы он не слал повторы, а владельцу сообщаем: нужен ручной разбор и возврат
            logger.error("Оплата по заказу %s не принята: %s", exc.order_number, exc.reason)
            await alert_admins(
                f"<b>Оплата по заказу #{html.escape(exc.order_number)} не принята автоматически</b>\n\n"
                f"Причина: {html.escape(exc.reason)}.\n"
                "Проверьте платёж в кабинете Т-Банка и при необходимости верните деньги покупателю вручную."
            )
    elif tx_status == "DEADLINE_EXPIRED":
        if (
            existing_ord.delivery_method == "ozon_russia"
            and existing_ord.payment_status == "pending"
            and existing_ord.order_status != "cancelled"
        ):
            # Для Ozon Доставки истечение одной сессии банка не отменяет заказ до конца суточного резерва:
            # покупатель сможет нажать «Оплатить заказ» позже и получить свежую сессию.
            existing_ord.payment_url_created_at = None
            await db.commit()
        else:
            await cancel_order(db=db, order_number=order_number, notify=True)
    elif tx_status in ("REJECTED", "CANCELED"):
        await cancel_order(db=db, order_number=order_number, notify=True)

    return PlainTextResponse("OK", status_code=200)


@router.post("/payments/demo/{order_number}/confirm", response_model=OrderOut)
async def confirm_demo_payment(
    order_number: str,
    db: AsyncSession = Depends(get_db),
    user: User | None = Depends(resolve_buyer_user),
) -> OrderOut:
    # На боевом сервере демо-оплата выключена всегда: иначе любой покупатель «оплатит» заказ бесплатно
    if not settings.demo_payments_allowed():
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Демо-оплата отключена на боевом сервере",
        )
    shop_cfg = await get_or_create_shop_settings(db)
    if shop_cfg.payment_mode != "demo":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Демо-подтверждение отключено при активном терминале Т-Банка",
        )

    order = await db.scalar(select(Order).where(Order.order_number == order_number))
    if order is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Заказ не найден")
    if user is None or order.user_id is None or order.user_id != user.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Нет доступа к чужому заказу")

    if order.payment_status == "awaiting_delivery_quote":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Счёт ещё не выставлен: продавец рассчитывает доставку Ozon и пришлёт кнопку оплаты",
        )

    try:
        paid_order = await mark_order_paid(db=db, order_number=order_number)
    except PaymentRejectedError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Заказ отменён, оплатить его нельзя") from exc
    return _order_to_out(paid_order)


@router.get("/admin/orders/{order_id}/label.pdf")
async def download_admin_order_label_pdf(
    order_id: int,
    _admin: dict[str, Any] = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Response:
    order = await db.scalar(
        select(Order).options(selectinload(Order.items)).where(Order.id == order_id)
    )
    if order is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Заказ не найден")

    pdf_bytes = generate_order_label_pdf(order)
    filename = f"orexa_label_{order.order_number}.pdf"
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'inline; filename="{filename}"'},
    )
