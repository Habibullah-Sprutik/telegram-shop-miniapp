import asyncio
import html
import logging
import re

from aiogram import F, Router
from aiogram.filters import Command, CommandStart
from aiogram.filters.command import CommandObject
from aiogram.types import BufferedInputFile, CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message
from sqlalchemy import func, select
from sqlalchemy.orm import selectinload

from app.bot.messages import (
    ORDER_STATUS_LABELS_RU,
    build_admin_cancel_confirm_keyboard,
    build_admin_order_keyboard,
    build_admin_ozon_presets_keyboard,
    build_admin_ozon_quote_keyboard,
    build_back_to_menu_keyboard,
    build_main_menu_keyboard,
    build_storefront_button,
    format_admin_order_card,
    format_admin_ozon_quote_request_card,
    format_bonuses_text,
    format_delivery_text,
    format_welcome_text,
    get_order_status_label_ru,
    is_https_webapp_url,
)
from app.config import settings
import app.database as db_mod
from app.models import Order, User
from app.routers.settings import get_or_create_shop_settings
from app.services.label_pdf import generate_order_label_pdf
from app.services.max_bot import send_max_message
from app.services.order_service import (
    get_or_register_tg_user,
    parse_ref_tg_id,
    set_ozon_delivery_fee_and_issue_invoice,
    update_order_status,
)

logger = logging.getLogger(__name__)
bot_router = Router(name="orexa_bot")

_BUYER_LOCKS: dict[int, asyncio.Lock] = {}
# Состояние ввода стоимости доставки Ozon администратором в чате бота: admin_tg_id -> order_number
_ADMIN_OZON_FEE_INPUT: dict[int, str] = {}


def _buyer_lock(tg_id: int) -> asyncio.Lock:
    lock = _BUYER_LOCKS.get(tg_id)
    if lock is None:
        if len(_BUYER_LOCKS) > 5000:
            for k in [k for k, v in _BUYER_LOCKS.items() if not v.locked()][:2500]:
                _BUYER_LOCKS.pop(k, None)
        lock = _BUYER_LOCKS[tg_id] = asyncio.Lock()
    return lock


async def _is_owner_anonymous_admin(message: Message) -> bool:
    sender_chat = getattr(message, "sender_chat", None)
    if sender_chat is None or sender_chat.id != message.chat.id or message.bot is None:
        return False
    try:
        admins = await message.bot.get_chat_administrators(message.chat.id)
    except Exception:
        return False
    return any(a.user.id in settings.admin_tg_ids for a in admins)


@bot_router.message(CommandStart())
async def cmd_start(message: Message, command: CommandObject) -> None:
    if message.from_user is None:
        return

    raw_arg = (command.args or "").strip()
    ref_tg_id = parse_ref_tg_id(raw_arg)

    async with db_mod.SessionLocal() as db:
        _, welcome_bonus = await get_or_register_tg_user(
            db,
            tg_id=message.from_user.id,
            first_name=message.from_user.first_name or "",
            username=message.from_user.username,
            ref_inviter_tg_id=ref_tg_id,
            raw_ref_param=raw_arg,
        )
        shop_cfg = await get_or_create_shop_settings(db)

    is_owner = message.from_user.id in settings.admin_tg_ids
    await message.answer(
        format_welcome_text(shop_cfg, welcome_bonus=welcome_bonus, is_admin=is_owner),
        reply_markup=build_main_menu_keyboard(is_admin=is_owner, shop_cfg=shop_cfg),
        parse_mode="HTML",
    )


@bot_router.callback_query(F.data == "menu:home")
async def cb_menu_home(callback: CallbackQuery) -> None:
    is_owner = callback.from_user.id in settings.admin_tg_ids
    async with db_mod.SessionLocal() as db:
        shop_cfg = await get_or_create_shop_settings(db)
    if isinstance(callback.message, Message):
        await callback.message.edit_text(
            format_welcome_text(shop_cfg, is_admin=is_owner),
            reply_markup=build_main_menu_keyboard(is_admin=is_owner, shop_cfg=shop_cfg),
            parse_mode="HTML",
        )
    await callback.answer()


@bot_router.callback_query(F.data == "menu:admin_info")
async def cb_menu_admin_info(callback: CallbackQuery) -> None:
    if callback.from_user.id not in settings.admin_tg_ids:
        await callback.answer("Недостаточно прав", show_alert=True)
        return
    from app.routers.auth import create_admin_magic_token

    base_url = settings.get_live_webapp_url()
    magic = create_admin_magic_token(callback.from_user.id)
    pc_url = f"{base_url}/admin?tg_magic={magic}"
    if isinstance(callback.message, Message):
        await callback.message.edit_text(
            "<b>Панель продавца OREXA</b>\n\n"
            "Одноразовая ссылка для быстрого входа с браузера ПК (действует 5 минут):\n"
            f"<code>{html.escape(pc_url)}</code>",
            reply_markup=build_back_to_menu_keyboard(),
            parse_mode="HTML",
        )
    await callback.answer()


@bot_router.callback_query(F.data == "menu:orders")
async def cb_menu_orders(callback: CallbackQuery) -> None:
    async with db_mod.SessionLocal() as db:
        user, _ = await get_or_register_tg_user(
            db,
            tg_id=callback.from_user.id,
            first_name=callback.from_user.first_name or "",
            username=callback.from_user.username,
        )
        orders = (
            await db.scalars(
                select(Order)
                .where(Order.user_id == user.id)
                .order_by(Order.created_at.desc())
                .limit(5)
            )
        ).all()

    if not orders:
        text = (
            "<b>Мои заказы</b>\n\n"
            "У вас пока нет оформленных заказов. Откройте витрину, чтобы собрать первую корзину от 100 г."
        )
    else:
        rows = ["<b>Последние заказы</b>", ""]
        for o in orders:
            st = get_order_status_label_ru(o)
            if o.payment_status == "paid":
                pay = "оплачен"
            elif o.payment_status == "awaiting_delivery_quote":
                pay = "расчёт доставки Ozon"
            else:
                pay = "ожидает оплаты"
            rows.append(f"• <b>#{o.order_number}</b> — {o.total_payable_rub} ₽ ({st}, {pay})")
        text = "\n".join(rows)

    if isinstance(callback.message, Message):
        await callback.message.edit_text(
            text,
            reply_markup=build_back_to_menu_keyboard(),
            parse_mode="HTML",
        )
    await callback.answer()


@bot_router.callback_query(F.data == "menu:bonuses")
async def cb_menu_bonuses(callback: CallbackQuery) -> None:
    async with db_mod.SessionLocal() as db:
        user, _ = await get_or_register_tg_user(
            db,
            tg_id=callback.from_user.id,
            first_name=callback.from_user.first_name or "",
            username=callback.from_user.username,
        )
        shop_cfg = await get_or_create_shop_settings(db)

    if isinstance(callback.message, Message):
        await callback.message.edit_text(
            format_bonuses_text(user, shop_cfg),
            reply_markup=build_back_to_menu_keyboard(),
            parse_mode="HTML",
        )
    await callback.answer()


@bot_router.callback_query(F.data == "menu:delivery")
async def cb_menu_delivery(callback: CallbackQuery) -> None:
    async with db_mod.SessionLocal() as db:
        shop_cfg = await get_or_create_shop_settings(db)

    if isinstance(callback.message, Message):
        await callback.message.edit_text(
            format_delivery_text(shop_cfg),
            reply_markup=build_back_to_menu_keyboard(shop_cfg),
            parse_mode="HTML",
            disable_web_page_preview=True,
        )
    await callback.answer()


@bot_router.callback_query(F.data == "menu:support")
async def cb_menu_support(callback: CallbackQuery) -> None:
    async with db_mod.SessionLocal() as db:
        shop_cfg = await get_or_create_shop_settings(db)

    kb_rows: list[list[InlineKeyboardButton]] = []
    sup_user = shop_cfg.support_tg_username.strip().lstrip("@")
    if sup_user:
        kb_rows.append(
            [InlineKeyboardButton(text=f"Написать @{sup_user}", url=f"https://t.me/{sup_user}")]
        )
    kb_rows.append([InlineKeyboardButton(text="Назад в меню", callback_data="menu:home")])

    text = (
        "<b>Поддержка магазина OREXA</b>\n\n"
        "Если нужно уточнить детали по товару, заказу или адресу доставки — "
        "просто <b>напишите ваш вопрос обычным сообщением прямо сюда в этот чат</b>.\n\n"
        "Продавец сразу получит сообщение и ответит вам здесь."
    )
    if isinstance(callback.message, Message):
        await callback.message.edit_text(
            text,
            reply_markup=InlineKeyboardMarkup(inline_keyboard=kb_rows),
            parse_mode="HTML",
        )
    await callback.answer()


# --- Закрытые команды и кнопки только для владельца магазина (ADMIN_TG_IDS) ---


@bot_router.message(Command("admin"))
async def cmd_admin(message: Message) -> None:
    is_owner_sender = message.from_user is not None and message.from_user.id in settings.admin_tg_ids
    if not is_owner_sender and not await _is_owner_anonymous_admin(message):
        return

    from app.routers.auth import create_admin_magic_token

    async with db_mod.SessionLocal() as db:
        active_count = await db.scalar(
            select(func.count(Order.id)).where(
                Order.payment_status == "paid",
                Order.order_status.in_(["new", "assembling", "delivering"]),
            )
        )
        ozon_wait_count = await db.scalar(
            select(func.count(Order.id)).where(
                Order.payment_status == "awaiting_delivery_quote",
                Order.order_status != "cancelled",
            )
        )
        paid_sum = await db.scalar(
            select(func.coalesce(func.sum(Order.total_payable_rub), 0)).where(Order.payment_status == "paid")
        )

    base_url = settings.get_live_webapp_url()
    admin_url = f"{base_url}/admin"
    owner_id = message.from_user.id if message.from_user else settings.admin_tg_ids[0]
    magic_token = create_admin_magic_token(owner_id)
    pc_magic_url = f"{admin_url}?tg_magic={magic_token}"

    kb_rows: list[list[InlineKeyboardButton]] = []
    admin_webapp_btn = build_storefront_button("Панель продавца", path="/admin")
    if admin_webapp_btn is not None:
        kb_rows.append([admin_webapp_btn])
    if is_https_webapp_url(pc_magic_url):
        kb_rows.append([InlineKeyboardButton(text="Открыть в браузере (вход в 1 клик, 5 мин)", url=pc_magic_url)])

    text = (
        "<b>Панель продавца OREXA</b>\n\n"
        f"• Оплаченных заказов в работе: <b>{active_count or 0}</b>\n"
        f"• Ждут расчёта Ozon Доставки: <b>{ozon_wait_count or 0}</b>\n"
        f"• Общая оплаченная выручка: <b>{paid_sum or 0} ₽</b>\n\n"
        f"Адрес с ПК: <code>{html.escape(admin_url)}</code>"
    )
    await message.answer(
        text,
        reply_markup=InlineKeyboardMarkup(inline_keyboard=kb_rows) if kb_rows else None,
        parse_mode="HTML",
    )


# --- Управление расчётом Ozon Доставки прямо из Telegram-бота продавца ---


@bot_router.callback_query(F.data.startswith("adm_ozon_set:"))
async def cb_admin_ozon_prompt_fee(callback: CallbackQuery) -> None:
    if callback.from_user.id not in settings.admin_tg_ids:
        await callback.answer("Недостаточно прав", show_alert=True)
        return
    order_number = (callback.data or "").split(":", 1)[1]
    _ADMIN_OZON_FEE_INPUT[callback.from_user.id] = order_number
    if isinstance(callback.message, Message):
        await callback.message.answer(
            f"<b>Стоимость Ozon Доставки для заказа #{html.escape(order_number)}</b>\n\n"
            "Выберите готовую сумму кнопкой ниже или <b>отправьте точную сумму числом в рублях</b> "
            "(например: <code>235</code>):",
            reply_markup=build_admin_ozon_presets_keyboard(order_number),
            parse_mode="HTML",
        )
    await callback.answer()


@bot_router.callback_query(F.data.startswith("adm_ozon_cancel_input:"))
async def cb_admin_ozon_cancel_input(callback: CallbackQuery) -> None:
    if callback.from_user.id not in settings.admin_tg_ids:
        await callback.answer("Недостаточно прав", show_alert=True)
        return
    _ADMIN_OZON_FEE_INPUT.pop(callback.from_user.id, None)
    if isinstance(callback.message, Message):
        await callback.message.edit_text("Ввод стоимости доставки отменён.")
    await callback.answer()


@bot_router.callback_query(F.data.startswith("adm_ozon_val:"))
async def cb_admin_ozon_apply_preset_fee(callback: CallbackQuery) -> None:
    if callback.from_user.id not in settings.admin_tg_ids:
        await callback.answer("Недостаточно прав", show_alert=True)
        return
    parts = (callback.data or "").split(":")
    if len(parts) != 3 or not parts[2].isdigit():
        await callback.answer()
        return
    _, order_number, fee_str = parts
    _ADMIN_OZON_FEE_INPUT.pop(callback.from_user.id, None)

    try:
        async with db_mod.SessionLocal() as db:
            updated = await set_ozon_delivery_fee_and_issue_invoice(
                db, order_number=order_number, delivery_fee_rub=int(fee_str)
            )
    except Exception as exc:
        detail = getattr(exc, "detail", None) or str(exc)
        await callback.answer(f"Ошибка: {detail}"[:190], show_alert=True)
        return

    if isinstance(callback.message, Message):
        await callback.message.edit_text(
            f"<b>Счёт выставлен покупателю · #{html.escape(updated.order_number)}</b>\n\n"
            f"• Доставка Ozon: <b>{updated.delivery_fee_rub} ₽</b>\n"
            f"• Итого к оплате клиентом: <b>{updated.total_payable_rub} ₽</b>\n\n"
            "<i>Как только покупатель оплатит счёт, сюда придёт уведомление и PDF-стикер 75×110 мм на сборку.</i>",
            parse_mode="HTML",
        )
    await callback.answer("Счёт отправлен покупателю!")


@bot_router.callback_query(F.data.startswith("adm_ozon_rem:"))
async def cb_admin_ozon_remind_pvz(callback: CallbackQuery) -> None:
    if callback.from_user.id not in settings.admin_tg_ids:
        await callback.answer("Недостаточно прав", show_alert=True)
        return
    order_number = (callback.data or "").split(":", 1)[1]
    async with db_mod.SessionLocal() as db:
        order = await db.scalar(
            select(Order).options(selectinload(Order.user)).where(Order.order_number == order_number)
        )
    if order is None or order.user is None:
        await callback.answer("Покупатель или заказ не найден", show_alert=True)
        return

    reminder_html = (
        f"<b>Заказ #{html.escape(order.order_number)} · Выберите ПВЗ в приложении Ozon</b>\n\n"
        f"Мы создали заявку на доставку в приложении Ozon по вашему номеру <b>{html.escape(order.customer_phone)}</b>.\n"
        "Пожалуйста, откройте приложение Ozon и выберите удобный пункт выдачи — "
        "сразу после этого мы пришлём сюда единую ссылку на оплату заказа."
    )

    delivered = False
    if order.user.platform == "max" and order.user.max_user_id:
        delivered = await send_max_message(user_id=order.user.max_user_id, text_html=reminder_html)
    elif order.user.tg_id > 0 and callback.bot is not None:
        try:
            await callback.bot.send_message(chat_id=order.user.tg_id, text=reminder_html, parse_mode="HTML")
            delivered = True
        except Exception as exc:
            logger.warning("Не удалось отправить напоминание ПВЗ покупателю %s: %s", order.user.tg_id, exc)

    if delivered:
        await callback.answer("Напоминание отправлено покупателю!", show_alert=True)
    else:
        await callback.answer("Не удалось доставить напоминание покупателю", show_alert=True)


@bot_router.callback_query(F.data.startswith("adm_ask_cancel:"))
async def cb_admin_ask_cancel(callback: CallbackQuery) -> None:
    if callback.from_user.id not in settings.admin_tg_ids:
        await callback.answer("Недостаточно прав", show_alert=True)
        return
    order_number = (callback.data or "").split(":", 1)[1]
    if isinstance(callback.message, Message):
        await callback.message.edit_reply_markup(
            reply_markup=build_admin_cancel_confirm_keyboard(order_number)
        )
    await callback.answer("Подтвердите отмену заказа")


@bot_router.callback_query(F.data.startswith("adm_back:"))
async def cb_admin_cancel_back(callback: CallbackQuery) -> None:
    if callback.from_user.id not in settings.admin_tg_ids:
        await callback.answer("Недостаточно прав", show_alert=True)
        return
    order_number = (callback.data or "").split(":", 1)[1]
    async with db_mod.SessionLocal() as db:
        order = await db.scalar(
            select(Order).options(selectinload(Order.items)).where(Order.order_number == order_number)
        )
    if order and isinstance(callback.message, Message):
        kb = (
            build_admin_ozon_quote_keyboard(order)
            if order.payment_status == "awaiting_delivery_quote"
            else build_admin_order_keyboard(order)
        )
        await callback.message.edit_reply_markup(reply_markup=kb)
    await callback.answer()


@bot_router.callback_query(F.data.startswith("adm_st:"))
async def cb_admin_change_status(callback: CallbackQuery) -> None:
    if callback.from_user.id not in settings.admin_tg_ids:
        await callback.answer("Недостаточно прав", show_alert=True)
        return

    parts = (callback.data or "").split(":")
    if len(parts) != 3:
        await callback.answer()
        return
    _, order_number, new_status = parts

    async with db_mod.SessionLocal() as db:
        order = await update_order_status(db=db, order_number=order_number, new_status=new_status)

    if isinstance(callback.message, Message):
        await callback.message.edit_text(
            format_admin_order_card(order),
            reply_markup=build_admin_order_keyboard(order),
            parse_mode="HTML",
        )
    await callback.answer(f"Статус обновлён: {ORDER_STATUS_LABELS_RU.get(order.order_status, order.order_status)}")


@bot_router.callback_query(F.data.startswith("adm_rev:"))
async def cb_admin_moderate_review(callback: CallbackQuery) -> None:
    if callback.from_user.id not in settings.admin_tg_ids:
        await callback.answer("Недостаточно прав", show_alert=True)
        return

    parts = (callback.data or "").split(":")
    if len(parts) != 3 or not parts[1].isdigit() or parts[2] not in ("approved", "rejected"):
        await callback.answer()
        return

    from app.routers.admin import moderate_review_by_id

    rev_id = int(parts[1])
    target_st = parts[2]
    try:
        async with db_mod.SessionLocal() as db:
            moderated = await moderate_review_by_id(db=db, review_id=rev_id, new_status=target_st)
    except Exception as exc:
        detail = getattr(exc, "detail", None) or str(exc)
        await callback.answer(f"Ошибка: {detail}"[:180], show_alert=True)
        return

    status_note = "ОДОБРЕН И ОПУБЛИКОВАН" if target_st == "approved" else "ОТКЛОНЁН"
    if isinstance(callback.message, Message):
        orig_html = callback.message.html_text or html.escape(callback.message.text or "")
        await callback.message.edit_text(
            f"{orig_html}\n\n<b>Статус модерации: {status_note}</b>",
            parse_mode="HTML",
            reply_markup=None,
        )
    await callback.answer(f"Отзыв #{moderated.id}: {status_note.lower()}")


@bot_router.callback_query(F.data.startswith("adm_pdf:"))
async def cb_admin_send_pdf(callback: CallbackQuery) -> None:
    if callback.from_user.id not in settings.admin_tg_ids:
        await callback.answer("Недостаточно прав", show_alert=True)
        return

    order_number = (callback.data or "").split(":", 1)[1]
    async with db_mod.SessionLocal() as db:
        order = await db.scalar(
            select(Order).options(selectinload(Order.items)).where(Order.order_number == order_number)
        )
    if order is None:
        await callback.answer("Заказ не найден", show_alert=True)
        return

    pdf_bytes = generate_order_label_pdf(order)
    doc = BufferedInputFile(pdf_bytes, filename=f"orexa_label_{order.order_number}.pdf")
    if callback.message is not None:
        await callback.message.answer_document(
            document=doc,
            caption=f"Термоэтикетка 75×110 мм для сборки заказа #{order.order_number}",
        )
    await callback.answer("PDF отправлен")


@bot_router.callback_query(F.data.startswith("auth2fa:"))
async def cb_admin_auth_2fa_decision(callback: CallbackQuery) -> None:
    if callback.from_user.id not in settings.admin_tg_ids:
        await callback.answer("Недостаточно прав", show_alert=True)
        return

    parts = (callback.data or "").split(":", 2)
    if len(parts) != 3:
        await callback.answer("Некорректный запрос", show_alert=True)
        return

    _, action, short_id = parts
    from app.routers.auth import resolve_2fa_button_decision

    outcome, st = resolve_2fa_button_decision(
        short_id,
        approve=(action == "yes"),
        admin_tg_id=callback.from_user.id,
    )
    if outcome == "expired" or st is None:
        if callback.message is not None:
            try:
                await callback.message.edit_reply_markup(reply_markup=None)
            except Exception:
                pass
        await callback.answer("Запрос уже истёк или использован", show_alert=True)
        return

    summary_lines = [
        "<b>Запрос на вход в Веб-админку OREXA</b>",
        "",
        f"<b>Логин:</b> <code>{html.escape(str(st.get('login', 'admin')))}</code>",
        f"<b>Устройство:</b> {html.escape(str(st.get('device', '')))}",
        f"<b>IP-адрес:</b> <code>{html.escape(str(st.get('client_ip', '')))}</code>",
        f"<b>Время:</b> {html.escape(str(st.get('time_msk', '')))}",
        "",
    ]
    if outcome == "approved":
        summary_lines.append("<b>✓ Вход подтверждён вами в Telegram.</b>")
        toast_msg = "Вход разрешён, панель открывается в браузере"
    else:
        summary_lines.append("<b>✕ Вход заблокирован, IP-адрес временно ограничен на 10 минут.</b>")
        toast_msg = "Вход заблокирован"

    if callback.message is not None:
        try:
            await callback.message.edit_text("\n".join(summary_lines), parse_mode="HTML")
        except Exception:
            pass
    await callback.answer(toast_msg)


# --- Привязка приватной супергруппы с Темами (Forum Topics) и живая поддержка (Telegram + MAX) ---


@bot_router.message(Command("bind_support"))
async def cmd_bind_support_forum(message: Message) -> None:
    is_owner_sender = message.from_user is not None and message.from_user.id in settings.admin_tg_ids
    if not is_owner_sender and not await _is_owner_anonymous_admin(message):
        return

    if message.chat.type not in ("supergroup", "group"):
        await message.reply(
            "Эту команду нужно отправить <b>внутри приватной группы</b>, где включены <b>Темы (Topics)</b> "
            "и бот назначен администратором.",
            parse_mode="HTML",
        )
        return

    if not getattr(message.chat, "is_forum", False):
        await message.reply(
            "В этой группе пока не включены <b>Темы (Topics)</b>.\n"
            "Откройте настройки группы -> включите переключатель «Темы» -> повторите <code>/bind_support</code>.",
            parse_mode="HTML",
        )
        return

    async with db_mod.SessionLocal() as db:
        shop_cfg = await get_or_create_shop_settings(db)
        shop_cfg.support_forum_chat_id = str(message.chat.id)
        await db.commit()

    await message.reply(
        f"<b>Группа поддержки привязана!</b> (<code>{message.chat.id}</code>)\n\n"
        "Теперь при обращении любого покупателя в Telegram или MAX здесь будет автоматически создаваться "
        "отдельная именная тема под этого человека. Просто пишите ответ внутри его темы!",
        parse_mode="HTML",
    )


async def _send_support_media_or_text(
    bot_obj: object,
    *,
    chat_id: int,
    header_html: str,
    message: Message,
    thread_id: int | None = None,
) -> None:
    raw_body = (message.text or getattr(message, "caption", None) or "").strip()
    full_html = f"{header_html}\n{html.escape(raw_body)}" if raw_body else header_html
    extra: dict[str, int] = {"message_thread_id": thread_id} if thread_id is not None else {}

    photos = getattr(message, "photo", None)
    doc = getattr(message, "document", None)
    if photos:
        await bot_obj.send_photo(  # type: ignore[attr-defined]
            chat_id=chat_id,
            photo=photos[-1].file_id,
            caption=full_html[:1024],
            parse_mode="HTML",
            **extra,
        )
    elif doc is not None:
        await bot_obj.send_document(  # type: ignore[attr-defined]
            chat_id=chat_id,
            document=doc.file_id,
            caption=full_html[:1024],
            parse_mode="HTML",
            **extra,
        )
    else:
        await bot_obj.send_message(  # type: ignore[attr-defined]
            chat_id=chat_id,
            text=full_html,
            parse_mode="HTML",
            **extra,
        )


@bot_router.message((F.text & ~F.text.startswith("/")) | F.photo | F.document)
async def handle_support_chat_messages(message: Message) -> None:
    has_text = bool(message.text and message.text.strip())
    has_media = bool(getattr(message, "photo", None) or getattr(message, "document", None))
    if message.from_user is None or (not has_text and not has_media):
        return

    sender_id = message.from_user.id

    # Если владелец в личке бота вводит числом цену Ozon Доставки после нажатия «Указать стоимость доставки»
    if message.chat.type == "private" and sender_id in _ADMIN_OZON_FEE_INPUT and has_text:
        raw_num = (message.text or "").strip().replace("₽", "").replace("р", "").replace(" ", "").strip()
        if raw_num.isascii() and raw_num.isdigit():
            fee_val = int(raw_num)
            target_order_num = _ADMIN_OZON_FEE_INPUT[sender_id]
            if fee_val < 0 or fee_val > 50_000:
                await message.reply(
                    f"Стоимость доставки должна быть от 0 до 50 000 ₽.\n"
                    f"Отправьте корректную сумму числом для заказа <b>#{html.escape(target_order_num)}</b> ещё раз:",
                    reply_markup=build_admin_ozon_presets_keyboard(target_order_num),
                    parse_mode="HTML",
                )
                return
            try:
                async with db_mod.SessionLocal() as db:
                    updated = await set_ozon_delivery_fee_and_issue_invoice(
                        db, order_number=target_order_num, delivery_fee_rub=fee_val
                    )
                _ADMIN_OZON_FEE_INPUT.pop(sender_id, None)
                await message.reply(
                    f"<b>Счёт выставлен покупателю · #{html.escape(updated.order_number)}</b>\n\n"
                    f"• Доставка Ozon: <b>{updated.delivery_fee_rub} ₽</b>\n"
                    f"• Итого к оплате клиентом: <b>{updated.total_payable_rub} ₽</b>\n\n"
                    "<i>Уведомление и стикер 75×110 мм на сборку придут сразу после оплаты.</i>",
                    parse_mode="HTML",
                )
            except Exception as exc:
                _ADMIN_OZON_FEE_INPUT.pop(sender_id, None)
                detail = getattr(exc, "detail", None) or str(exc)
                await message.reply(f"Не удалось выставить счёт: {detail}")
            return

    async with db_mod.SessionLocal() as db:
        shop_cfg = await get_or_create_shop_settings(db)
        forum_chat_id_str = shop_cfg.support_forum_chat_id.strip()

    # СЦЕНАРИЙ А: Сообщение написано внутри привязанной приватной группы с Темами (ответ продавца в теме клиента!)
    if forum_chat_id_str and str(message.chat.id) == forum_chat_id_str:
        if not message.message_thread_id or message.bot is None:
            return
        bot_own_id = getattr(message.bot, "id", None)
        if bot_own_id is not None and sender_id == bot_own_id:
            return
        if message.from_user.is_bot and sender_id != 1087968824:
            return
        async with db_mod.SessionLocal() as db:
            buyer = await db.scalar(
                select(User).where(User.support_topic_id == message.message_thread_id)
            )
        if buyer is None:
            return
        if buyer.platform == "max" and buyer.max_user_id:
            raw_body = (message.text or getattr(message, "caption", None) or "").strip()
            if raw_body:
                ok = await send_max_message(
                    user_id=buyer.max_user_id,
                    text_html=f"<b>Поддержка OREXA:</b>\n{html.escape(raw_body)}",
                )
                if not ok:
                    await message.reply("Не удалось доставить текстовый ответ покупателю в MAX.")
            else:
                await message.reply("В мессенджер MAX из темы отправляются текстовые сообщения — добавьте текст ответа.")
            return
        try:
            await _send_support_media_or_text(
                message.bot,
                chat_id=buyer.tg_id,
                header_html="<b>Поддержка OREXA:</b>\n",
                message=message,
            )
        except Exception as exc:
            await message.reply(f"Не удалось доставить сообщение покупателю: {exc}")
        return

    if message.chat.type != "private":
        return

    # СЦЕНАРИЙ Б (Запасной): Владелец ответил через Reply в личке с ботом (#TG... или #MAX...)
    if sender_id in settings.admin_tg_ids and message.reply_to_message:
        orig_text = message.reply_to_message.text or message.reply_to_message.caption or ""
        m_max = re.search(r"#MAX(\d+)", orig_text)
        if m_max:
            target_max_id = int(m_max.group(1))
            raw_body = (message.text or getattr(message, "caption", None) or "").strip()
            if raw_body:
                ok = await send_max_message(
                    user_id=target_max_id,
                    text_html=f"<b>Поддержка OREXA:</b>\n{html.escape(raw_body)}",
                )
                await message.reply("Ответ доставлен покупателю в MAX." if ok else "Ошибка доставки в MAX.")
                return
        m_tg = re.search(r"#TG(\d+)", orig_text)
        if m_tg and message.bot is not None:
            target_tg_id = int(m_tg.group(1))
            try:
                await _send_support_media_or_text(
                    message.bot,
                    chat_id=target_tg_id,
                    header_html="<b>Поддержка OREXA:</b>\n",
                    message=message,
                )
                await message.reply("Ответ доставлен покупателю.")
            except Exception as exc:
                await message.reply(f"Не удалось отправить ответ: {exc}")
            return

    if sender_id in settings.admin_tg_ids:
        return

    # СЦЕНАРИЙ В: Покупатель написал вопрос в личку бота
    if message.bot is None:
        return

    async with _buyer_lock(sender_id):
        await _forward_buyer_question(message, sender_id, forum_chat_id_str)


async def _forward_buyer_question(message: Message, sender_id: int, forum_chat_id_str: str) -> None:
    assert message.from_user is not None and message.bot is not None
    async with db_mod.SessionLocal() as db:
        user, _ = await get_or_register_tg_user(
            db,
            tg_id=sender_id,
            first_name=message.from_user.first_name or "",
            username=message.from_user.username,
        )
        last_order = await db.scalar(
            select(Order).where(Order.user_id == user.id).order_by(Order.created_at.desc()).limit(1)
        )

        uname = f"@{html.escape(message.from_user.username)}" if message.from_user.username else "без @username"
        phone_info = f", тел: {html.escape(user.phone)}" if user.phone else ""
        order_info = f"\nПоследний заказ: <b>#{last_order.order_number}</b>" if last_order else ""

        if forum_chat_id_str:
            topic_id = user.support_topic_id
            topic_title = f"{(user.first_name or 'Клиент')[:40]} · #{sender_id}"

            try:
                forum_chat_id = int(forum_chat_id_str)
                if topic_id is None:
                    created_topic = await message.bot.create_forum_topic(
                        chat_id=forum_chat_id,
                        name=topic_title,
                    )
                    topic_id = created_topic.message_thread_id
                    user.support_topic_id = topic_id
                    await db.commit()
                    await message.bot.send_message(
                        chat_id=forum_chat_id,
                        message_thread_id=topic_id,
                        text=(
                            f"<b>Карточка покупателя</b> · <code>#TG{sender_id}</code>\n"
                            f"Имя: <b>{html.escape(user.first_name or 'Покупатель')}</b> ({uname}{phone_info})"
                            f"{order_info}\n\n"
                            "<i>Все сообщения и фото, которые вы отправите в этой теме, бот сразу передаст покупателю.</i>"
                        ),
                        parse_mode="HTML",
                    )

                try:
                    await _send_support_media_or_text(
                        message.bot,
                        chat_id=forum_chat_id,
                        header_html="<b>Клиент:</b>",
                        message=message,
                        thread_id=topic_id,
                    )
                except Exception:
                    recreated = await message.bot.create_forum_topic(
                        chat_id=forum_chat_id,
                        name=topic_title,
                    )
                    user.support_topic_id = recreated.message_thread_id
                    await db.commit()
                    await _send_support_media_or_text(
                        message.bot,
                        chat_id=forum_chat_id,
                        header_html=f"<b>Клиент ({uname}{phone_info}):</b>",
                        message=message,
                        thread_id=recreated.message_thread_id,
                    )

                await message.answer("Сообщение передано в поддержку. Ответим вам прямо в этом чате.")
                return
            except Exception as exc:
                logger.warning("Не удалось отправить в группу с темами %s (переключаемся на личку админа): %s", forum_chat_id_str, exc)

    header_dm = (
        f"<b>Вопрос от покупателя</b> · <code>#TG{sender_id}</code>\n"
        f"Имя: <b>{html.escape(user.first_name or 'Покупатель')}</b> ({uname}{phone_info})"
        f"{order_info}\n"
        "<i>(Ответьте через Reply на это сообщение)</i>\n"
    )

    for admin_id in settings.admin_tg_ids:
        try:
            await _send_support_media_or_text(
                message.bot,
                chat_id=admin_id,
                header_html=header_dm,
                message=message,
            )
        except Exception as exc:
            logger.warning("Не удалось доставить вопрос админу %s: %s", admin_id, exc)

    await message.answer("Сообщение передано продавцу. Ответим вам прямо в этом чате.")
