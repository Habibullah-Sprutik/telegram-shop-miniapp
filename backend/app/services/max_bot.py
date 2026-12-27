from collections.abc import Awaitable, Callable
import html
import logging
from typing import Any

import httpx
from sqlalchemy import select

from app.bot.messages import (
    ORDER_STATUS_LABELS_RU,
    format_buyer_ozon_invoice_ready,
    format_buyer_paid_receipt,
    format_buyer_status_update,
    format_delivery_text,
    format_welcome_text,
    is_https_webapp_url,
)
from app.config import settings
import app.database as db_mod
from app.models import Order, ShopSettings, User
from app.routers.settings import get_or_create_shop_settings
from app.services.order_service import (
    build_smart_order_pay_url,
    get_or_register_max_user,
    register_order_paid_callback,
    register_order_status_callback,
    register_ozon_invoice_ready_callback,
)
from app.services.tbank import get_russian_ca_ssl_context

logger = logging.getLogger(__name__)

MaxSendHook = Callable[[int, str, list[list[dict[str, Any]]] | None], Awaitable[None]]
_test_max_sender: MaxSendHook | None = None


def set_max_sender_for_testing(sender: MaxSendHook | None) -> None:
    global _test_max_sender
    _test_max_sender = sender


def _build_store_open_button(text: str = "Открыть магазин OREXA") -> dict[str, Any] | None:
    base_url = settings.get_live_webapp_url()
    if not is_https_webapp_url(base_url):
        return None
    bot_uname = (settings.max_bot_username or "orexa_max_bot").strip().lstrip("@")
    return {
        "type": "open_app",
        "text": text,
        "web_app": bot_uname,
    }


def build_max_main_keyboard(shop_cfg: ShopSettings | None = None) -> list[list[dict[str, Any]]]:
    rows: list[list[dict[str, Any]]] = []
    open_btn = _build_store_open_button("Открыть магазин OREXA")
    if open_btn is not None:
        rows.append([open_btn])

    rows.append(
        [
            {"type": "callback", "text": "Мои заказы", "payload": "max_menu:orders"},
            {"type": "callback", "text": "Баллы и друзья", "payload": "max_menu:bonuses"},
        ]
    )
    rows.append(
        [
            {"type": "callback", "text": "Доставка и Ozon", "payload": "max_menu:delivery"},
            {"type": "callback", "text": "Поддержка", "payload": "max_menu:support"},
        ]
    )

    if shop_cfg is not None:
        channel_row: list[dict[str, Any]] = []
        if shop_cfg.max_channel_url.strip().startswith("https://"):
            channel_row.append({"type": "link", "text": "Канал в MAX", "url": shop_cfg.max_channel_url.strip()})
        if shop_cfg.tg_channel_url.strip().startswith("https://"):
            channel_row.append({"type": "link", "text": "Канал в Telegram", "url": shop_cfg.tg_channel_url.strip()})
        if channel_row:
            rows.append(channel_row)

    return rows


def build_max_back_keyboard() -> list[list[dict[str, Any]]]:
    rows: list[list[dict[str, Any]]] = []
    open_btn = _build_store_open_button("Открыть витрину")
    if open_btn is not None:
        rows.append([open_btn])
    rows.append([{"type": "callback", "text": "Назад в меню", "payload": "max_menu:home"}])
    return rows


def _convert_open_app_to_link_buttons(
    buttons: list[list[dict[str, Any]]], fallback_url: str
) -> list[list[dict[str, Any]]]:
    converted: list[list[dict[str, Any]]] = []
    for row in buttons:
        new_row: list[dict[str, Any]] = []
        for btn in row:
            if btn.get("type") == "open_app":
                new_row.append({"type": "link", "text": btn.get("text", "Открыть магазин"), "url": fallback_url})
            else:
                new_row.append(btn)
        converted.append(new_row)
    return converted


def _build_message_body(text_html: str, buttons: list[list[dict[str, Any]]] | None = None) -> dict[str, Any]:
    body: dict[str, Any] = {
        "text": text_html,
        "format": "html",
    }
    if buttons:
        body["attachments"] = [
            {
                "type": "inline_keyboard",
                "payload": {"buttons": buttons},
            }
        ]
    return body


async def send_max_message(
    user_id: int,
    text_html: str,
    buttons: list[list[dict[str, Any]]] | None = None,
) -> bool:
    if _test_max_sender is not None:
        await _test_max_sender(user_id, text_html, buttons)
        return True

    token = settings.max_bot_token.strip()
    if not token or user_id <= 0:
        return False

    api_base = settings.max_api_base_url.rstrip("/")
    headers = {"Authorization": token}
    body = _build_message_body(text_html, buttons)

    try:
        async with httpx.AsyncClient(timeout=10.0, verify=get_russian_ca_ssl_context(), trust_env=False) as client:
            resp = await client.post(f"{api_base}/messages", params={"user_id": user_id}, headers=headers, json=body)
            if resp.status_code == 400 and buttons and any(
                b.get("type") == "open_app" for r in buttons for b in r
            ):
                # Если в кабинете «MAX для бизнеса» ещё не вписан URL мини-приложения, подменяем open_app на прямую ссылку
                live_url = settings.get_live_webapp_url()
                if is_https_webapp_url(live_url):
                    fb_body = _build_message_body(
                        text_html, _convert_open_app_to_link_buttons(buttons, live_url)
                    )
                    resp = await client.post(
                        f"{api_base}/messages", params={"user_id": user_id}, headers=headers, json=fb_body
                    )
            if resp.status_code >= 400:
                logger.warning("MAX API /messages ответил %s: %s", resp.status_code, resp.text[:250])
                return False
            return True
    except Exception as exc:
        logger.warning("Ошибка отправки сообщения в MAX пользователю %s: %s", user_id, exc)
        return False


async def answer_max_callback(
    callback_id: str,
    *,
    text_html: str | None = None,
    buttons: list[list[dict[str, Any]]] | None = None,
    notification: str | None = None,
) -> None:
    if _test_max_sender is not None:
        return
    token = settings.max_bot_token.strip()
    if not token or not callback_id:
        return

    payload: dict[str, Any] = {}
    if notification:
        payload["notification"] = notification
    if text_html is not None:
        payload["message"] = _build_message_body(text_html, buttons)

    api_base = settings.max_api_base_url.rstrip("/")
    try:
        async with httpx.AsyncClient(timeout=10.0, verify=get_russian_ca_ssl_context(), trust_env=False) as client:
            resp = await client.post(
                f"{api_base}/answers",
                params={"callback_id": callback_id},
                headers={"Authorization": token},
                json=payload,
            )
            if resp.status_code == 400 and text_html is not None and buttons:
                live_url = settings.get_live_webapp_url()
                if is_https_webapp_url(live_url):
                    payload["message"] = _build_message_body(
                        text_html, _convert_open_app_to_link_buttons(buttons, live_url)
                    )
                    await client.post(
                        f"{api_base}/answers",
                        params={"callback_id": callback_id},
                        headers={"Authorization": token},
                        json=payload,
                    )
    except Exception as exc:
        logger.warning("Ошибка ответа на callback MAX %s: %s", callback_id, exc)


def format_max_bonuses_text(user: User, shop_cfg: ShopSettings) -> str:
    bot_uname = (settings.max_bot_username or "orexa_max_bot").strip().lstrip("@")
    max_uid = user.max_user_id or abs(user.tg_id)
    ref_link = f"https://max.ru/{bot_uname}?start=ref_max_{max_uid}"
    return "\n".join(
        [
            "<b>Баллы и добрые дела</b>",
            "",
            f"Ваш баланс: <b>{user.bonus_balance_rub} баллов</b> (1 балл = 1 ₽)",
            f"Направлено на благотворительность с ваших покупок: <b>{user.charity_total_rub} ₽</b>",
            "",
            f"• С каждого заказа начисляется <b>{shop_cfg.bonus_cashback_percent}%</b> баллами",
            f"• Баллами можно оплатить до <b>{shop_cfg.max_bonus_pay_percent}%</b> стоимости корзины",
            f"• Пригласите друга: друг получит <b>+{shop_cfg.referral_friend_bonus_rub}</b> баллов на старт, "
            f"а вы <b>+{shop_cfg.referral_inviter_bonus_rub}</b> баллов после его первой покупки",
            "",
            "Ваша ссылка для друзей в MAX:",
            f"<code>{html.escape(ref_link)}</code>",
        ]
    )


async def notify_max_on_order_paid(order: Order) -> None:
    if order.user is None or not order.user.max_user_id:
        return
    await send_max_message(
        user_id=order.user.max_user_id,
        text_html=format_buyer_paid_receipt(order),
        buttons=build_max_back_keyboard(),
    )


async def notify_max_on_order_status_changed(order: Order) -> None:
    if order.user is None or not order.user.max_user_id:
        return
    buttons: list[list[dict[str, Any]]] | None = None
    if order.order_status == "completed":
        btn = _build_store_open_button("Оставить отзыв о заказе")
        if btn is not None:
            buttons = [[btn]]
    await send_max_message(
        user_id=order.user.max_user_id,
        text_html=format_buyer_status_update(order),
        buttons=buttons,
    )


async def notify_max_on_ozon_invoice_ready(order: Order) -> None:
    if order.user is None or not order.user.max_user_id:
        return
    buttons: list[list[dict[str, Any]]] = []
    pay_btn_url = order.payment_url
    if pay_btn_url and "demo_pay=" not in pay_btn_url:
        pay_btn_url = build_smart_order_pay_url(order.order_number)
    if pay_btn_url and pay_btn_url.startswith("https://"):
        buttons.append(
            [
                {
                    "type": "link",
                    "text": f"Оплатить заказ ({order.total_payable_rub} ₽)",
                    "url": pay_btn_url,
                }
            ]
        )
    open_btn = _build_store_open_button("Открыть заказ в магазине")
    if open_btn is not None:
        buttons.append([open_btn])

    await send_max_message(
        user_id=order.user.max_user_id,
        text_html=format_buyer_ozon_invoice_ready(order),
        buttons=buttons or None,
    )


def setup_max_callbacks() -> None:
    register_order_paid_callback(notify_max_on_order_paid)
    register_order_status_callback(notify_max_on_order_status_changed)
    register_ozon_invoice_ready_callback(notify_max_on_ozon_invoice_ready)


async def ensure_max_webhook_registered() -> None:
    """
    На боевом сервере (APP_ENV=production и HTTPS-домен) автоматически регистрирует
    защищённый вебхук /api/max/webhook в MAX Bot API и убирает старые сторонние подписки.
    """
    setup_max_callbacks()
    if settings.app_env != "production" or not settings.enable_max_webhook_registration:
        return
    token = settings.max_bot_token.strip()
    base_url = settings.get_live_webapp_url()
    if not token or not is_https_webapp_url(base_url):
        return

    target_url = f"{base_url}/api/max/webhook"
    secret = settings.get_max_webhook_secret()
    api_base = settings.max_api_base_url.rstrip("/")
    headers = {"Authorization": token}

    try:
        async with httpx.AsyncClient(timeout=12.0, verify=get_russian_ca_ssl_context(), trust_env=False) as client:
            cur = await client.get(f"{api_base}/subscriptions", headers=headers)
            if cur.status_code == 200:
                subs = cur.json().get("subscriptions") or []
                for sub in subs:
                    old_url = str(sub.get("url") or "")
                    if old_url and old_url != target_url:
                        await client.delete(
                            f"{api_base}/subscriptions",
                            params={"url": old_url},
                            headers=headers,
                        )
                        logger.info("Удалён старый сторонний вебхук MAX: %s", old_url)

            reg = await client.post(
                f"{api_base}/subscriptions",
                headers=headers,
                json={
                    "url": target_url,
                    "update_types": ["bot_started", "message_created", "message_callback"],
                    "secret": secret,
                },
            )
            if reg.status_code < 400:
                logger.info("Вебхук MAX успешно привязан к %s", target_url)
            else:
                logger.warning("Не удалось зарегистрировать вебхук MAX (%s): %s", reg.status_code, reg.text[:200])

            # Обновляем меню команд бота MAX (актуальный маршрут /me/commands с резервным /me)
            cmd_resp = await client.patch(
                f"{api_base}/me/commands",
                headers=headers,
                json={
                    "commands": [
                        {"name": "start", "description": "Открыть меню и магазин OREXA"},
                    ]
                },
            )
            if cmd_resp.status_code == 404:
                await client.patch(
                    f"{api_base}/me",
                    headers=headers,
                    json={
                        "commands": [
                            {"name": "start", "description": "Открыть меню и магазин OREXA"},
                        ]
                    },
                )
    except Exception as exc:
        logger.warning("Сбой автонастройки вебхука MAX: %s", exc)


async def handle_max_update(update_payload: dict[str, Any]) -> None:
    """Обработка входящих событий от мессенджера MAX (bot_started, message_created, message_callback)."""
    update_type = str(update_payload.get("update_type") or "")

    if update_type == "bot_started":
        raw_user = update_payload.get("user") or {}
        uid = raw_user.get("user_id") or raw_user.get("id")
        if not uid:
            return
        max_uid = int(uid)
        first_name = str(raw_user.get("first_name") or raw_user.get("name") or "")
        username = raw_user.get("username")
        start_payload = str(update_payload.get("payload") or "").strip()

        async with db_mod.SessionLocal() as db:
            _, welcome_bonus = await get_or_register_max_user(
                db,
                max_user_id=max_uid,
                first_name=first_name,
                username=username,
                raw_ref_param=start_payload,
            )
            shop_cfg = await get_or_create_shop_settings(db)

        await send_max_message(
            user_id=max_uid,
            text_html=format_welcome_text(shop_cfg, welcome_bonus=welcome_bonus),
            buttons=build_max_main_keyboard(shop_cfg),
        )
        return

    if update_type == "message_callback":
        cb = update_payload.get("callback") or {}
        cb_id = str(cb.get("callback_id") or "")
        action = str(cb.get("payload") or "")
        raw_user = cb.get("user") or {}
        uid = raw_user.get("user_id") or raw_user.get("id")
        if not uid:
            return
        max_uid = int(uid)
        first_name = str(raw_user.get("first_name") or raw_user.get("name") or "")
        username = raw_user.get("username")

        async with db_mod.SessionLocal() as db:
            user, _ = await get_or_register_max_user(
                db, max_user_id=max_uid, first_name=first_name, username=username
            )
            shop_cfg = await get_or_create_shop_settings(db)

            if action == "max_menu:home":
                await answer_max_callback(
                    cb_id,
                    text_html=format_welcome_text(shop_cfg),
                    buttons=build_max_main_keyboard(shop_cfg),
                )
            elif action == "max_menu:bonuses":
                await answer_max_callback(
                    cb_id,
                    text_html=format_max_bonuses_text(user, shop_cfg),
                    buttons=build_max_back_keyboard(),
                )
            elif action == "max_menu:delivery":
                await answer_max_callback(
                    cb_id,
                    text_html=format_delivery_text(shop_cfg),
                    buttons=build_max_back_keyboard(),
                )
            elif action == "max_menu:support":
                await answer_max_callback(
                    cb_id,
                    text_html=(
                        "<b>Поддержка магазина OREXA</b>\n\n"
                        "Если нужно уточнить детали по товару, заказу или доставке — "
                        "просто <b>напишите ваш вопрос обычным сообщением прямо в этот чат</b>.\n\n"
                        "Продавец сразу получит сообщение и ответит вам здесь."
                    ),
                    buttons=build_max_back_keyboard(),
                )
            elif action == "max_menu:orders":
                orders = (
                    await db.scalars(
                        select(Order)
                        .where(Order.user_id == user.id)
                        .order_by(Order.created_at.desc())
                        .limit(5)
                    )
                ).all()
                if not orders:
                    txt = (
                        "<b>Мои заказы</b>\n\n"
                        "У вас пока нет оформленных заказов. Откройте витрину, чтобы собрать первую корзину от 100 г."
                    )
                else:
                    rows = ["<b>Последние заказы</b>", ""]
                    for o in orders:
                        st = ORDER_STATUS_LABELS_RU.get(o.order_status, o.order_status)
                        if o.payment_status == "paid":
                            pay = "оплачен"
                        elif o.payment_status == "awaiting_delivery_quote":
                            pay = "расчёт доставки Ozon"
                        else:
                            pay = "ожидает оплаты"
                        rows.append(f"• <b>#{o.order_number}</b> — {o.total_payable_rub} ₽ ({st}, {pay})")
                    txt = "\n".join(rows)
                await answer_max_callback(cb_id, text_html=txt, buttons=build_max_back_keyboard())
        return

    if update_type == "message_created":
        msg = update_payload.get("message") or {}
        sender = msg.get("sender") or {}
        if sender.get("is_bot"):
            return
        uid = sender.get("user_id") or sender.get("id")
        if not uid:
            return
        max_uid = int(uid)
        first_name = str(sender.get("first_name") or sender.get("name") or "")
        username = sender.get("username")
        body = msg.get("body") or {}
        raw_text = str(body.get("text") or "").strip()
        if not raw_text:
            return

        async with db_mod.SessionLocal() as db:
            user, welcome_bonus = await get_or_register_max_user(
                db, max_user_id=max_uid, first_name=first_name, username=username
            )
            shop_cfg = await get_or_create_shop_settings(db)
            forum_chat_id_str = shop_cfg.support_forum_chat_id.strip()
            last_order = await db.scalar(
                select(Order).where(Order.user_id == user.id).order_by(Order.created_at.desc()).limit(1)
            )

        if raw_text.lower().startswith("/start"):
            parts = raw_text.split(maxsplit=1)
            ref_arg = parts[1].strip() if len(parts) > 1 else ""
            if ref_arg:
                async with db_mod.SessionLocal() as db:
                    _, extra_bonus = await get_or_register_max_user(
                        db,
                        max_user_id=max_uid,
                        first_name=first_name,
                        username=username,
                        raw_ref_param=ref_arg,
                    )
                    welcome_bonus = welcome_bonus or extra_bonus
            await send_max_message(
                user_id=max_uid,
                text_html=format_welcome_text(shop_cfg, welcome_bonus=welcome_bonus),
                buttons=build_max_main_keyboard(shop_cfg),
            )
            return

        # Пересылаем вопрос клиента из MAX напрямую продавцу в группу поддержки с Темами в Telegram!
        from app.bot.runner import forward_max_support_question_to_telegram

        await forward_max_support_question_to_telegram(
            user=user,
            text=raw_text,
            forum_chat_id_str=forum_chat_id_str,
            last_order_number=last_order.order_number if last_order else None,
        )
        await send_max_message(
            user_id=max_uid,
            text_html="Сообщение передано в поддержку OREXA. Ответим вам прямо в этом чате.",
        )
