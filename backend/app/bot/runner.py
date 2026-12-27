import asyncio
import html
import logging

from aiogram import Bot, Dispatcher
from aiogram.types import (
    BotCommand,
    BotCommandScopeAllChatAdministrators,
    BotCommandScopeChat,
    BotCommandScopeDefault,
    BufferedInputFile,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    MenuButtonCommands,
    MenuButtonWebApp,
    WebAppInfo,
)

from app.bot.handlers import bot_router
from app.bot.messages import (
    build_admin_order_keyboard,
    build_admin_ozon_quote_keyboard,
    build_storefront_button,
    format_admin_order_card,
    format_admin_ozon_quote_request_card,
    format_buyer_ozon_invoice_ready,
    format_buyer_paid_receipt,
    format_buyer_status_update,
    is_https_webapp_url,
)
from app.config import settings
import app.database as db_mod
from app.models import Order, User
from app.services.label_pdf import generate_order_label_pdf
from app.services.order_service import (
    build_smart_order_pay_url,
    register_order_contact_updated_callback,
    register_order_paid_callback,
    register_order_refund_alert_callback,
    register_order_status_callback,
    register_ozon_invoice_ready_callback,
    register_ozon_quote_requested_callback,
)

logger = logging.getLogger(__name__)

_bot_instance: Bot | None = None
_dp_instance: Dispatcher | None = None
_polling_task: asyncio.Task[None] | None = None


def get_bot() -> Bot | None:
    return _bot_instance


def set_bot_for_testing(bot: Bot | None) -> None:
    global _bot_instance
    _bot_instance = bot


async def alert_admins(
    text_html: str,
    reply_markup: InlineKeyboardMarkup | None = None,
) -> None:
    """Срочное сообщение владельцам магазина."""
    bot = get_bot()
    if bot is None:
        return
    for admin_tg_id in settings.admin_tg_ids:
        try:
            await bot.send_message(
                chat_id=admin_tg_id,
                text=text_html,
                reply_markup=reply_markup,
                parse_mode="HTML",
            )
        except Exception as exc:
            logger.warning("Не удалось отправить предупреждение админу %s: %s", admin_tg_id, exc)


async def notify_on_ozon_quote_requested(order: Order) -> None:
    """Отправляет продавцу в Telegram карточку новой заявки Ozon Доставки для расчёта стоимости ПВЗ."""
    bot = get_bot()
    if bot is None or not settings.admin_tg_ids:
        return

    card_html = format_admin_ozon_quote_request_card(order)
    kb = build_admin_ozon_quote_keyboard(order)
    for admin_tg_id in settings.admin_tg_ids:
        try:
            await bot.send_message(
                chat_id=admin_tg_id,
                text=card_html,
                reply_markup=kb,
                parse_mode="HTML",
            )
        except Exception as exc:
            logger.warning("Не удалось отправить заявку Ozon админу %s: %s", admin_tg_id, exc)


async def notify_tg_buyer_on_ozon_invoice_ready(order: Order) -> None:
    """Отправляет покупателю в Telegram единую кнопку оплаты после того, как продавец ввёл цену доставки Ozon."""
    bot = get_bot()
    if bot is None or order.user is None or order.user.tg_id <= 0:
        return

    rows: list[list[InlineKeyboardButton]] = []
    pay_btn_url = order.payment_url
    if pay_btn_url and "demo_pay=" not in pay_btn_url:
        pay_btn_url = build_smart_order_pay_url(order.order_number)
    if pay_btn_url and pay_btn_url.startswith("https://"):
        rows.append(
            [
                InlineKeyboardButton(
                    text=f"Оплатить заказ ({order.total_payable_rub} ₽)",
                    url=pay_btn_url,
                )
            ]
        )
    store_btn = build_storefront_button("Открыть заказ в магазине")
    if store_btn is not None:
        rows.append([store_btn])

    try:
        sent_msg = await bot.send_message(
            chat_id=order.user.tg_id,
            text=format_buyer_ozon_invoice_ready(order),
            reply_markup=InlineKeyboardMarkup(inline_keyboard=rows) if rows else None,
            parse_mode="HTML",
        )
        msg_id = getattr(sent_msg, "message_id", None)
        if isinstance(msg_id, int) and msg_id > 0:
            async with db_mod.SessionLocal() as db:
                db_ord = await db.get(Order, order.id)
                if db_ord is not None:
                    db_ord.ozon_invoice_tg_msg_id = msg_id
                    await db.commit()
    except Exception as exc:
        logger.warning("Не удалось отправить счёт Ozon покупателю ТГ %s: %s", order.user.tg_id, exc)


async def _close_old_tg_ozon_invoice_button(bot: Bot, order: Order, closed_note: str) -> None:
    """Убирает устаревшую кнопку «Оплатить заказ» со старого сообщения счёта Ozon после оплаты или отмены."""
    if order.user is None or order.user.tg_id <= 0 or not order.ozon_invoice_tg_msg_id:
        return
    if not hasattr(bot, "edit_message_text"):
        return
    try:
        await bot.edit_message_text(
            chat_id=order.user.tg_id,
            message_id=order.ozon_invoice_tg_msg_id,
            text=(
                f"<b>Счёт по заказу #{html.escape(order.order_number)}</b>\n"
                f"Итого: {order.total_payable_rub} ₽ (включая доставку Ozon {order.delivery_fee_rub} ₽)\n\n"
                f"<b>{html.escape(closed_note)}</b>"
            ),
            reply_markup=None,
            parse_mode="HTML",
        )
    except Exception:
        pass


async def notify_on_order_paid(order: Order) -> None:
    bot = get_bot()
    if bot is None:
        return

    # 1. Отправляем чек покупателю в Telegram (и убираем старую кнопку оплаты со счёта Ozon, чтобы не путать клиента)
    if order.user is not None and order.user.tg_id > 0:
        await _close_old_tg_ozon_invoice_button(bot, order, "✓ Оплачен — чек и статус сборки отправлены ниже.")
        try:
            await bot.send_message(
                chat_id=order.user.tg_id,
                text=format_buyer_paid_receipt(order),
                parse_mode="HTML",
            )
        except Exception as exc:
            logger.warning("Не удалось отправить чек покупателю %s: %s", order.user.tg_id, exc)

    # 2. Отправляем карточку сборки + готовый PDF 75×110 мм всем администраторам (и для ТГ-, и для MAX-заказов!)
    if settings.admin_tg_ids:
        pdf_bytes = generate_order_label_pdf(order)
        filename = f"orexa_label_{order.order_number}.pdf"
        card_html = format_admin_order_card(order)
        kb = build_admin_order_keyboard(order)

        for admin_tg_id in settings.admin_tg_ids:
            try:
                await bot.send_message(
                    chat_id=admin_tg_id,
                    text=card_html,
                    reply_markup=kb,
                    parse_mode="HTML",
                )
                await bot.send_document(
                    chat_id=admin_tg_id,
                    document=BufferedInputFile(pdf_bytes, filename=filename),
                    caption=f"Стикер сборки 75×110 мм · #{order.order_number}",
                )
            except Exception as exc:
                logger.warning("Не удалось отправить заказ администратору %s: %s", admin_tg_id, exc)


async def notify_on_order_status_changed(order: Order) -> None:
    bot = get_bot()
    if bot is None or order.user is None or order.user.tg_id <= 0:
        return

    if order.order_status == "cancelled":
        await _close_old_tg_ozon_invoice_button(bot, order, "Заказ отменён — счёт больше не активен.")

    reply_markup: InlineKeyboardMarkup | None = None
    if order.order_status == "completed":
        btn = build_storefront_button("Оставить отзыв о заказе")
        if btn is not None:
            reply_markup = InlineKeyboardMarkup(inline_keyboard=[[btn]])

    try:
        await bot.send_message(
            chat_id=order.user.tg_id,
            text=format_buyer_status_update(order),
            reply_markup=reply_markup,
            parse_mode="HTML",
        )
    except Exception as exc:
        logger.warning("Не удалось отправить статус покупателю %s: %s", order.user.tg_id, exc)


async def forward_max_support_question_to_telegram(
    *,
    user: User,
    text: str,
    forum_chat_id_str: str,
    last_order_number: str | None = None,
) -> None:
    """Пересылает вопрос покупателя из мессенджера MAX в единую ТГ-группу поддержки продавца."""
    bot = get_bot()
    if bot is None or not user.max_user_id:
        return

    max_uid = user.max_user_id
    uname = f"@{html.escape(user.username)}" if user.username else "клиент MAX"
    phone_info = f", тел: {html.escape(user.phone)}" if user.phone else ""
    order_info = f"\nПоследний заказ: <b>#{html.escape(last_order_number)}</b>" if last_order_number else ""

    if forum_chat_id_str:
        try:
            forum_chat_id = int(forum_chat_id_str)
            topic_id = user.support_topic_id
            topic_title = f"{(user.first_name or 'Клиент')[:34]} · MAX #{max_uid}"
            if topic_id is None:
                created = await bot.create_forum_topic(chat_id=forum_chat_id, name=topic_title)
                topic_id = created.message_thread_id
                async with db_mod.SessionLocal() as db:
                    db_user = await db.get(User, user.id)
                    if db_user is not None:
                        db_user.support_topic_id = topic_id
                        await db.commit()
                await bot.send_message(
                    chat_id=forum_chat_id,
                    message_thread_id=topic_id,
                    text=(
                        f"<b>Карточка покупателя (MAX)</b> · <code>#MAX{max_uid}</code>\n"
                        f"Имя: <b>{html.escape(user.first_name or 'Покупатель')}</b> ({uname}{phone_info})"
                        f"{order_info}\n\n"
                        "<i>Напишите текстовый ответ в этой теме — бот доставит его клиенту прямо в MAX.</i>"
                    ),
                    parse_mode="HTML",
                )
            try:
                await bot.send_message(
                    chat_id=forum_chat_id,
                    message_thread_id=topic_id,
                    text=f"<b>Клиент (MAX):</b>\n{html.escape(text)}",
                    parse_mode="HTML",
                )
            except Exception:
                recreated = await bot.create_forum_topic(chat_id=forum_chat_id, name=topic_title)
                async with db_mod.SessionLocal() as db:
                    db_user = await db.get(User, user.id)
                    if db_user is not None:
                        db_user.support_topic_id = recreated.message_thread_id
                        await db.commit()
                await bot.send_message(
                    chat_id=forum_chat_id,
                    message_thread_id=recreated.message_thread_id,
                    text=f"<b>Клиент (MAX · {uname}{phone_info}):</b>\n{html.escape(text)}",
                    parse_mode="HTML",
                )
            return
        except Exception as exc:
            logger.warning("Не удалось переслать вопрос MAX в форум-группу: %s", exc)

    dm_text = (
        f"<b>Вопрос от покупателя из MAX</b> · <code>#MAX{max_uid}</code>\n"
        f"Имя: <b>{html.escape(user.first_name or 'Покупатель')}</b> ({uname}{phone_info})"
        f"{order_info}\n"
        "<i>(Ответьте через Reply на это сообщение)</i>\n\n"
        f"{html.escape(text)}"
    )
    await alert_admins(dm_text)


def setup_bot_callbacks() -> None:
    register_order_paid_callback(notify_on_order_paid)
    register_order_status_callback(notify_on_order_status_changed)
    register_order_contact_updated_callback(notify_on_order_contact_updated)
    register_order_refund_alert_callback(notify_on_order_refund_alert)
    register_ozon_quote_requested_callback(notify_on_ozon_quote_requested)
    register_ozon_invoice_ready_callback(notify_tg_buyer_on_ozon_invoice_ready)


async def notify_on_order_refund_alert(order: Order, refund_ok: bool, note: str) -> None:
    if refund_ok:
        await alert_admins(
            f"<b>Автовозврат средств по заказу #{html.escape(order.order_number)} выполнен</b>\n\n"
            f"Сумма: <b>{order.total_payable_rub} ₽</b> ({html.escape(note)})."
        )
    else:
        await alert_admins(
            f"<b>Внимание: проверьте возврат средств по заказу #{html.escape(order.order_number)}</b>\n\n"
            f"Заказ отменён на сумму <b>{order.total_payable_rub} ₽</b>, но автовозврат Т-Банка не прошёл: "
            f"<code>{html.escape(note)}</code>.\n"
            "Проверьте и при необходимости верните деньги вручную в личном кабинете Т-Бизнес."
        )


async def notify_on_order_contact_updated(order: Order) -> None:
    bot = get_bot()
    if bot is None or not settings.admin_tg_ids:
        return

    # Для заявки Ozon Доставки (ещё БЕЗ оплаты) отправляем обновлённую карточку расчёта с кнопкой выставления счёта (БЕЗ преждевременного PDF-стикера!)
    if order.delivery_method == "ozon_russia" and order.payment_status != "paid":
        card_html = (
            "<b>Клиент обновил город / телефон в заявке Ozon</b>\n\n"
            + format_admin_ozon_quote_request_card(order)
        )
        kb = build_admin_ozon_quote_keyboard(order)
        for admin_tg_id in settings.admin_tg_ids:
            try:
                await bot.send_message(
                    chat_id=admin_tg_id,
                    text=card_html,
                    reply_markup=kb,
                    parse_mode="HTML",
                )
            except Exception as exc:
                logger.warning("Не удалось отправить обновлённую заявку Ozon админу %s: %s", admin_tg_id, exc)
        return

    text = (
        f"<b>Обновлены данные доставки в заказе #{order.order_number}</b>\n\n"
        f"Имя: <b>{html.escape(order.customer_name)}</b>\n"
        f"Телефон: {html.escape(order.customer_phone)}\n"
        f"Новый адрес: <b>{html.escape(order.delivery_address)}</b>\n"
        f"Комментарий: {html.escape(order.comment or '-')}"
    )
    pdf_bytes = generate_order_label_pdf(order)
    filename = f"orexa_label_{order.order_number}_updated.pdf"

    for admin_tg_id in settings.admin_tg_ids:
        try:
            await bot.send_message(chat_id=admin_tg_id, text=text, parse_mode="HTML")
            await bot.send_document(
                chat_id=admin_tg_id,
                document=BufferedInputFile(pdf_bytes, filename=filename),
                caption=f"Обновлённый стикер 75×110 мм · #{order.order_number}",
            )
        except Exception as exc:
            logger.warning("Не удалось отправить обновлённый адрес админу %s: %s", admin_tg_id, exc)


async def start_bot_polling_if_configured() -> None:
    global _bot_instance, _dp_instance, _polling_task
    setup_bot_callbacks()

    if not settings.enable_bot_polling:
        return

    token = settings.bot_token.strip()
    if not token:
        logger.info("BOT_TOKEN не задан в .env — поллинг Telegram-бота пропущен (API работает штатно).")
        return

    _bot_instance = Bot(token=token)
    if _dp_instance is None:
        _dp_instance = Dispatcher()
    if bot_router.parent_router is None:
        _dp_instance.include_router(bot_router)

    async def _run_polling() -> None:
        assert _dp_instance is not None and _bot_instance is not None
        while True:
            try:
                await _bot_instance.delete_webhook(drop_pending_updates=False)
                await _bot_instance.set_my_commands(
                    commands=[BotCommand(command="start", description="Открыть меню и магазин OREXA")],
                    scope=BotCommandScopeDefault(),
                )
                await _bot_instance.set_my_commands(
                    commands=[BotCommand(command="bind_support", description="Привязать эту группу с Темами для поддержки")],
                    scope=BotCommandScopeAllChatAdministrators(),
                )
                for admin_tg_id in settings.admin_tg_ids:
                    try:
                        await _bot_instance.set_my_commands(
                            commands=[
                                BotCommand(command="start", description="Открыть меню и магазин OREXA"),
                                BotCommand(command="admin", description="Панель продавца и сводка заказов"),
                            ],
                            scope=BotCommandScopeChat(chat_id=admin_tg_id),
                        )
                    except Exception:
                        pass
                base_url = settings.get_live_webapp_url()
                if is_https_webapp_url(base_url):
                    await _bot_instance.set_chat_menu_button(
                        menu_button=MenuButtonWebApp(text="Магазин", web_app=WebAppInfo(url=base_url))
                    )
                else:
                    await _bot_instance.set_chat_menu_button(menu_button=MenuButtonCommands())
                await _dp_instance.start_polling(_bot_instance, handle_signals=False)
                break
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.error("Сбой поллинга Telegram-бота (автоперезапуск через 5 сек): %s", exc)
                await asyncio.sleep(5)

    _polling_task = asyncio.create_task(_run_polling())


async def stop_bot_polling() -> None:
    global _bot_instance, _polling_task
    if _polling_task is not None:
        _polling_task.cancel()
        try:
            await _polling_task
        except asyncio.CancelledError:
            pass
        _polling_task = None

    if _bot_instance is not None:
        session = getattr(_bot_instance, "session", None)
        if session is not None:
            await session.close()
        _bot_instance = None
