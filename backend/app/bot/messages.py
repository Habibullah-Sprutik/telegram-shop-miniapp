import html
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo

from app.config import settings
from app.models import Order, ShopSettings, User
from app.services.label_pdf import (
    calc_order_total_weight_grams,
    format_packaging_ru,
    format_quantity_ru,
    format_weight_total_ru,
)

ORDER_STATUS_LABELS_RU = {
    "new": "Принят",
    "assembling": "На сборке",
    "delivering": "Передан курьеру",
    "completed": "Доставлен",
    "cancelled": "Отменён",
}


def get_order_status_label_ru(order: Order) -> str:
    if order.order_status == "delivering" and order.delivery_method == "ozon_russia":
        return "Передан в Ozon"
    return ORDER_STATUS_LABELS_RU.get(order.order_status, order.order_status)


def is_https_webapp_url(url: str) -> bool:
    return url.strip().lower().startswith("https://")


def build_storefront_button(text: str = "Открыть магазин", path: str = "") -> InlineKeyboardButton | None:
    base = settings.get_live_webapp_url()
    if not is_https_webapp_url(base):
        return None
    full_url = f"{base}{path}"
    return InlineKeyboardButton(text=text, web_app=WebAppInfo(url=full_url))


def build_main_menu_keyboard(
    is_admin: bool = False,
    shop_cfg: ShopSettings | None = None,
) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []

    if is_admin:
        # Чистое рабочее меню владельца без покупательской «Поддержки» и лишних кнопок
        admin_webapp_btn = build_storefront_button("Панель продавца", path="/admin")
        if admin_webapp_btn is not None:
            rows.append([admin_webapp_btn])
            rows.append([InlineKeyboardButton(text="Вход с компьютера (ссылка)", callback_data="menu:admin_info")])
        else:
            rows.append([InlineKeyboardButton(text="Панель продавца", callback_data="menu:admin_info")])

        store_preview_btn = build_storefront_button("Открыть витрину магазина")
        if store_preview_btn is not None:
            rows.append([store_preview_btn])

        if shop_cfg is not None:
            admin_ch_row: list[InlineKeyboardButton] = []
            if shop_cfg.tg_channel_url.strip().startswith("https://"):
                admin_ch_row.append(
                    InlineKeyboardButton(text="Канал в Telegram", url=shop_cfg.tg_channel_url.strip())
                )
            if shop_cfg.max_channel_url.strip().startswith("https://"):
                admin_ch_row.append(
                    InlineKeyboardButton(text="Канал в MAX", url=shop_cfg.max_channel_url.strip())
                )
            if admin_ch_row:
                rows.append(admin_ch_row)

        return InlineKeyboardMarkup(inline_keyboard=rows)

    store_btn = build_storefront_button("Открыть магазин OREXA")
    if store_btn is not None:
        rows.append([store_btn])

    rows.append(
        [
            InlineKeyboardButton(text="Мои заказы", callback_data="menu:orders"),
            InlineKeyboardButton(text="Баллы и друзья", callback_data="menu:bonuses"),
        ]
    )
    rows.append(
        [
            InlineKeyboardButton(text="Доставка и Ozon", callback_data="menu:delivery"),
            InlineKeyboardButton(text="Поддержка", callback_data="menu:support"),
        ]
    )

    if shop_cfg is not None:
        channel_row: list[InlineKeyboardButton] = []
        if shop_cfg.tg_channel_url.strip().startswith("https://"):
            channel_row.append(
                InlineKeyboardButton(text="Канал в Telegram", url=shop_cfg.tg_channel_url.strip())
            )
        if shop_cfg.max_channel_url.strip().startswith("https://"):
            channel_row.append(
                InlineKeyboardButton(text="Канал в MAX", url=shop_cfg.max_channel_url.strip())
            )
        if channel_row:
            rows.append(channel_row)

    return InlineKeyboardMarkup(inline_keyboard=rows)


def build_back_to_menu_keyboard(shop_cfg: ShopSettings | None = None) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    if shop_cfg is not None:
        ch_row: list[InlineKeyboardButton] = []
        if shop_cfg.tg_channel_url.strip().startswith("https://"):
            ch_row.append(InlineKeyboardButton(text="Канал в Telegram", url=shop_cfg.tg_channel_url.strip()))
        if shop_cfg.max_channel_url.strip().startswith("https://"):
            ch_row.append(InlineKeyboardButton(text="Канал в MAX", url=shop_cfg.max_channel_url.strip()))
        if ch_row:
            rows.append(ch_row)
    store_btn = build_storefront_button("Открыть витрину")
    if store_btn is not None:
        rows.append([store_btn])
    rows.append([InlineKeyboardButton(text="Назад в меню", callback_data="menu:home")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def build_admin_order_keyboard(order: Order) -> InlineKeyboardMarkup:
    num = order.order_number
    if order.order_status in ("cancelled", "completed"):
        return InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text="Печать 75×110 PDF повторно", callback_data=f"adm_pdf:{num}")]
            ]
        )

    is_ozon = order.delivery_method == "ozon_russia"
    deliver_btn_text = "Передан в Ozon" if is_ozon else "Передать курьеру"

    status_row: list[InlineKeyboardButton] = []
    if order.order_status == "new":
        status_row.append(InlineKeyboardButton(text="Начать сборку", callback_data=f"adm_st:{num}:assembling"))
    if order.order_status in ("new", "assembling"):
        status_row.append(InlineKeyboardButton(text=deliver_btn_text, callback_data=f"adm_st:{num}:delivering"))
    if order.order_status in ("assembling", "delivering"):
        status_row.append(InlineKeyboardButton(text="Доставлен", callback_data=f"adm_st:{num}:completed"))

    rows: list[list[InlineKeyboardButton]] = []
    if status_row:
        rows.append(status_row)
    rows.append(
        [
            InlineKeyboardButton(text="Стикер 75×110 PDF", callback_data=f"adm_pdf:{num}"),
            InlineKeyboardButton(text="Отменить заказ", callback_data=f"adm_ask_cancel:{num}"),
        ]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def build_admin_ozon_quote_keyboard(order: Order) -> InlineKeyboardMarkup:
    num = order.order_number
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="Указать стоимость доставки и выставить счёт",
                    callback_data=f"adm_ozon_set:{num}",
                )
            ],
            [
                InlineKeyboardButton(
                    text="Напомнить клиенту выбрать ПВЗ",
                    callback_data=f"adm_ozon_rem:{num}",
                ),
                InlineKeyboardButton(
                    text="Отменить заявку",
                    callback_data=f"adm_ask_cancel:{num}",
                ),
            ],
        ]
    )


def build_admin_ozon_presets_keyboard(order_number: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="150 ₽", callback_data=f"adm_ozon_val:{order_number}:150"),
                InlineKeyboardButton(text="200 ₽", callback_data=f"adm_ozon_val:{order_number}:200"),
                InlineKeyboardButton(text="250 ₽", callback_data=f"adm_ozon_val:{order_number}:250"),
                InlineKeyboardButton(text="300 ₽", callback_data=f"adm_ozon_val:{order_number}:300"),
            ],
            [
                InlineKeyboardButton(text="350 ₽", callback_data=f"adm_ozon_val:{order_number}:350"),
                InlineKeyboardButton(text="450 ₽", callback_data=f"adm_ozon_val:{order_number}:450"),
                InlineKeyboardButton(text="600 ₽", callback_data=f"adm_ozon_val:{order_number}:600"),
                InlineKeyboardButton(text="0 ₽", callback_data=f"adm_ozon_val:{order_number}:0"),
            ],
            [InlineKeyboardButton(text="Отмена ввода", callback_data=f"adm_ozon_cancel_input:{order_number}")],
        ]
    )


def build_admin_cancel_confirm_keyboard(order_number: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="Да, отменить и вернуть остаток",
                    callback_data=f"adm_st:{order_number}:cancelled",
                ),
                InlineKeyboardButton(text="Нет, назад", callback_data=f"adm_back:{order_number}"),
            ]
        ]
    )


def format_welcome_text(shop_cfg: ShopSettings, welcome_bonus: int = 0, is_admin: bool = False) -> str:
    if is_admin:
        return "\n".join(
            [
                "<b>OREXA · Управление магазином</b>",
                "",
                "Сюда приходят оплаченные заказы со стикерами <b>75×110 мм</b> и заявки на расчёт <b>Ozon Доставки</b>.",
                "Управлять товарами, ценами, скидками, остатками и аудиторией можно в панели продавца ниже.",
            ]
        )
    lines = [
        "<b>OREXA · Сухофрукты, орехи и специи</b>",
        "",
        "Натуральные сухофрукты без сахара, свежие орехи, цукаты, специи, чай и мёд на развес от 100 г.",
        "",
        f"• По гп. Янино-1 бесплатная доставка от <b>{shop_cfg.yanino_free_delivery_from_rub} ₽</b>",
        "• В другие города России отправляем в удобный ПВЗ через <b>Ozon Доставку</b>",
        f"• <b>{shop_cfg.charity_percent}%</b> с каждой покупки направляем на благотворительность",
    ]
    if welcome_bonus > 0:
        lines.extend(
            [
                "",
                f"Вам начислено <b>+{welcome_bonus} баллов</b> по приглашению друга (1 балл = 1 ₽).",
            ]
        )
    live_url = settings.get_live_webapp_url()
    if not is_https_webapp_url(live_url):
        lines.extend(
            [
                "",
                f"<i>Локальный адрес витрины для теста:</i> <code>{html.escape(live_url)}</code>",
            ]
        )
    return "\n".join(lines)


def format_bonuses_text(user: User, shop_cfg: ShopSettings) -> str:
    bot_user = settings.bot_username.lstrip("@")
    ref_link = f"https://t.me/{bot_link_clean(bot_user)}?start=ref_{user.tg_id}"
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
            "Ваша ссылка для друзей:",
            f"<code>{html.escape(ref_link)}</code>",
        ]
    )


def bot_link_clean(username: str) -> str:
    return username.strip() or "orexa_shop_bot"


def format_delivery_text(shop_cfg: ShopSettings) -> str:
    lines = [
        "<b>Доставка и получение</b>",
        "",
        "<b>1. Городской посёлок Янино-1</b>",
        f"• При заказе от <b>{shop_cfg.yanino_free_delivery_from_rub} ₽</b> доставка бесплатная",
        f"• При заказе до {shop_cfg.yanino_free_delivery_from_rub} ₽ стоимость доставки {shop_cfg.yanino_delivery_fee_rub} ₽",
    ]
    if shop_cfg.pickup_enabled and shop_cfg.pickup_address.strip():
        lines.append(f"• Самовывоз: {html.escape(shop_cfg.pickup_address.strip())}")
    lines.extend(
        [
            "",
            "<b>2. Другие города России (Ozon Доставка в ПВЗ)</b>",
            "• В корзине выберите вкладку «Другой город РФ», укажите город и номер телефона от вашего приложения Ozon.",
            "• В приложении Ozon подтвердите заявку и выберите удобный пункт выдачи на карте.",
            "• Сразу после этого вам в бот придёт единая кнопка оплаты (товары + доставка Ozon одним чеком).",
        ]
    )
    return "\n".join(lines)


def format_buyer_ozon_invoice_ready(order: Order) -> str:
    goods_rub = int(order.items_subtotal_rub) + int(order.packaging_total_rub)
    lines = [
        f"<b>Счёт по заказу #{html.escape(order.order_number)} готов к оплате</b>",
        "",
        f"Товары и упаковка: {goods_rub} ₽",
        f"Доставка Ozon ({html.escape(order.delivery_address)}): <b>{order.delivery_fee_rub} ₽</b>",
    ]
    if order.bonus_spent_rub > 0:
        lines.append(f"Списано баллов: -{order.bonus_spent_rub} ₽")
    lines.extend(
        [
            "",
            f"<b>Итого к оплате одним чеком: {order.total_payable_rub} ₽</b>",
            "",
            "После оплаты мы сразу соберём и передадим вашу посылку в Ozon.",
        ]
    )
    return "\n".join(lines)


def format_buyer_paid_receipt(order: Order) -> str:
    item_lines = [
        f"• {html.escape(it.product_name_snapshot)} ({format_quantity_ru(it)}, {format_packaging_ru(it)}) - {it.line_total_rub} ₽"
        for it in order.items
    ]
    lines = [
        f"<b>Заказ #{order.order_number} оплачен и принят в сборку</b>",
        "",
        *item_lines,
        "",
    ]
    if order.delivery_fee_rub > 0:
        deliv_lbl = "Доставка Ozon" if order.delivery_method == "ozon_russia" else "Доставка"
        lines.append(f"{deliv_lbl}: {order.delivery_fee_rub} ₽")
    if order.bonus_spent_rub > 0:
        lines.append(f"Списано баллов: -{order.bonus_spent_rub} ₽")
    lines.append(f"<b>Итого оплачено: {order.total_payable_rub} ₽</b>")

    if order.charity_amount_rub > 0:
        lines.append(f"На благотворительность с вашего заказа: <b>{order.charity_amount_rub} ₽</b>")
    if order.bonus_earned_rub > 0:
        lines.append(f"Начислен кэшбэк: <b>+{order.bonus_earned_rub} баллов</b>")

    if order.delivery_method == "ozon_russia":
        lines.extend(
            [
                "",
                f"Город / ПВЗ Ozon: {html.escape(order.delivery_address)}",
                "Мы сообщим сюда, когда заказ будет собран и передан в доставку Ozon.",
            ]
        )
    else:
        lines.extend(
            [
                "",
                f"Адрес: {html.escape(order.delivery_address)}",
                "Мы сообщим сюда, когда заказ будет собран и передан курьеру.",
            ]
        )
    return "\n".join(lines)


def _format_buyer_contact_tag(order: Order) -> str:
    buyer_user = order.__dict__.get("user")
    if buyer_user is None:
        return ""
    if getattr(buyer_user, "platform", "telegram") == "max" or getattr(buyer_user, "max_user_id", None):
        max_id = getattr(buyer_user, "max_user_id", None) or abs(getattr(buyer_user, "tg_id", 0))
        uname = f" · @{html.escape(buyer_user.username)}" if buyer_user.username else ""
        id_part = f" · ID {max_id}" if max_id else ""
        return f" (MAX{uname}{id_part})"
    if buyer_user.username:
        return f" (Telegram · @{html.escape(buyer_user.username)})"
    if buyer_user.tg_id > 0:
        return f' (Telegram · <a href="tg://user?id={buyer_user.tg_id}">ID {buyer_user.tg_id}</a>)'
    return ""


def format_admin_ozon_quote_request_card(order: Order) -> str:
    total_grams = calc_order_total_weight_grams(list(order.items))
    item_lines = [
        f"{idx}. <b>{html.escape(it.product_name_snapshot)}</b> — {format_quantity_ru(it)} · {format_packaging_ru(it)} ({it.line_total_rub} ₽)"
        for idx, it in enumerate(order.items, start=1)
    ]
    contact_tag = _format_buyer_contact_tag(order)
    lines = [
        f"<b>Заявка Ozon Доставка · #{order.order_number}</b> (ждёт расчёта ПВЗ)",
        "",
        f"Клиент: <b>{html.escape(order.customer_name)}</b>{contact_tag}",
        f"Телефон Ozon: <code>{html.escape(order.customer_phone)}</code>",
        f"Город: <b>{html.escape(order.delivery_address)}</b>",
        f"Расчётный вес товаров: <b>{format_weight_total_ru(total_grams)}</b>",
    ]
    if order.comment.strip():
        lines.append(f"Комментарий: {html.escape(order.comment.strip())}")
    lines.extend(
        [
            "",
            "<b>Состав (пока НЕ собирать — ждём оплаты):</b>",
            *item_lines,
            "",
            f"Товары (с учётом баллов): <b>{order.total_payable_rub} ₽</b>",
            "",
            "<i>Создайте заявку по номеру клиента в приложении Ozon. Когда клиент выберет ПВЗ и Ozon покажет цену доставки — укажите её кнопкой ниже.</i>",
        ]
    )
    return "\n".join(lines)


def format_admin_order_card(order: Order) -> str:
    status_ru = get_order_status_label_ru(order)
    if order.payment_status == "paid":
        paid_ru = "ОПЛАЧЕН — можно собирать"
    elif order.payment_status == "awaiting_delivery_quote":
        paid_ru = "ждёт расчёта Ozon"
    else:
        paid_ru = order.payment_status

    total_grams = calc_order_total_weight_grams(list(order.items))
    item_lines = [
        f"{idx}. <b>{html.escape(it.product_name_snapshot)}</b>\n   {format_quantity_ru(it)} · {format_packaging_ru(it)} ({it.line_total_rub} ₽)"
        for idx, it in enumerate(order.items, start=1)
    ]

    contact_str = _format_buyer_contact_tag(order)
    is_ozon = order.delivery_method == "ozon_russia"
    deliv_header = "OZON ДОСТАВКА" if is_ozon else "ЯНИНО-1"
    addr_label = "Город / ПВЗ" if is_ozon else "Адрес"

    lines = [
        f"<b>Заказ #{order.order_number} · {deliv_header}</b>",
        f"Статус: <b>{status_ru}</b> ({paid_ru})",
        "",
        f"Клиент: <b>{html.escape(order.customer_name)}</b>{contact_str}",
        f"Телефон: {html.escape(order.customer_phone)}",
        f"{addr_label}: {html.escape(order.delivery_address)}",
        f"Вес позиций: <b>{format_weight_total_ru(total_grams)}</b>",
    ]
    if order.comment.strip():
        lines.append(f"Комментарий: {html.escape(order.comment.strip())}")
    lines.extend(["", "<b>Состав сборки:</b>", *item_lines, ""])
    if order.delivery_fee_rub > 0:
        lines.append(f"Доставка: {order.delivery_fee_rub} ₽")
    lines.append(f"<b>Сумма: {order.total_payable_rub} ₽</b>")
    return "\n".join(lines)


def format_buyer_status_update(order: Order) -> str:
    num = order.order_number
    if order.order_status == "assembling":
        return f"<b>Заказ #{num} на сборке</b>\n\nВзвешиваем и упаковываем ваши продукты."
    if order.order_status == "delivering":
        if order.delivery_method == "ozon_russia":
            return (
                f"<b>Заказ #{num} передан в доставку Ozon</b>\n\n"
                "Отслеживать движение посылки до вашего пункта выдачи можно в приложении Ozon."
            )
        return f"<b>Заказ #{num} передан курьеру</b>\n\nСкоро доставим по адресу: {html.escape(order.delivery_address)}."
    if order.order_status == "completed":
        return (
            f"<b>Заказ #{num} доставлен</b>\n\n"
            "Спасибо за покупку в OREXA! Будем рады вашей оценке в профиле магазина."
        )
    if order.order_status == "cancelled":
        return (
            f"<b>Заказ #{num} отменён</b>\n\n"
            "Если при оформлении списывались баллы, они уже возвращены на ваш баланс."
        )
    return f"Статус заказа #{num}: {get_order_status_label_ru(order)}"
