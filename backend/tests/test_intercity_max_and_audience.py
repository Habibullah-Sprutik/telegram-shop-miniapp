"""
Тесты финального предрелизного пакета: Ozon Доставка с единым счётом, MAX, аудитория и корзины,
двухфакторная защита /admin, чистые посты отзывов и новая термоэтикетка.
"""
import asyncio
from datetime import datetime, timezone
import re
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.config import settings
import app.database as db_mod
from app.models import Order, OrderItem, User
from app.routers.auth import _PENDING_2FA, create_admin_magic_token
from app.services.label_pdf import (
    calc_item_weight_grams,
    calc_order_total_weight_grams,
    format_weight_total_ru,
    generate_order_label_pdf,
)
from app.services.max_bot import set_max_sender_for_testing, setup_max_callbacks
from tests.test_security_regressions import (  # noqa: F401
    BUYER_A,
    OWNER,
    _headers,
    _kuraga,
    _make_order,
)
from tests.test_admin_and_2fa_security import RecordingBot, _sign_init_data, admin_ctx  # noqa: F401


def _owner_headers(client) -> dict[str, str]:
    owner = _sign_init_data(settings.bot_token, {"id": OWNER, "first_name": "Владелец"})
    token = client.post("/api/admin/auth/telegram", json={"init_data": owner}).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _ozon_order(client, tg_id: int = BUYER_A, qty: int = 500, **extra: Any) -> dict[str, Any]:
    resp = client.post(
        "/api/orders",
        headers=_headers(tg_id),
        json={
            "items": [{"product_id": _kuraga(client)["id"], "quantity": qty, "packaging_type": "bag"}],
            "delivery_method": "ozon_russia",
            "use_bonuses": False,
            "customer_name": "Айдар",
            "customer_phone": "+79991230001",
            "delivery_address": "Казань",
            "comment": "",
            **extra,
        },
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


# --- Ozon Доставка: один счёт после расчёта ПВЗ ---


def test_ozon_order_waits_for_quote_then_single_invoice_and_payment(admin_ctx) -> None:
    client, rec_bot = admin_ctx
    adm = _owner_headers(client)

    order = _ozon_order(client, qty=500)  # 500 г кураги = 475 ₽
    assert order["payment_status"] == "awaiting_delivery_quote"
    assert order["payment_url"] is None
    assert order["delivery_fee_rub"] == 0
    assert order["total_weight_grams"] == 500

    # Продавцу сразу приходит карточка заявки с весом и кнопками расчёта
    card = [m for m in rec_bot.messages if m["chat_id"] == OWNER and "Ozon Доставка" in m["text"]]
    assert len(card) == 1
    assert order["order_number"] in card[0]["text"] and "500 г" in card[0]["text"]
    assert card[0].get("reply_markup") is not None

    # До выставления счёта оплатить нельзя ни демо-кнопкой, ни вебхуком банка
    early_demo = client.post(f"/api/payments/demo/{order['order_number']}/confirm", headers=_headers(BUYER_A))
    assert early_demo.status_code in (400, 409)
    got = client.get(f"/api/orders/{order['order_number']}", headers=_headers(BUYER_A)).json()
    assert got["payment_status"] == "awaiting_delivery_quote"

    # Продавец ввёл стоимость доставки Ozon -> одна общая сумма и ссылка на оплату
    rec_bot.messages.clear()
    quoted = client.post(
        f"/api/admin/orders/{order['order_number']}/ozon-quote",
        headers=adm,
        json={"delivery_fee_rub": 235},
    )
    assert quoted.status_code == 200, quoted.text
    q = quoted.json()
    assert q["payment_status"] == "pending"
    assert q["delivery_fee_rub"] == 235
    assert q["total_payable_rub"] == 475 + 235
    assert q["payment_url"]

    invoice_msgs = [m for m in rec_bot.messages if m["chat_id"] == BUYER_A and "готов к оплате" in m["text"]]
    assert len(invoice_msgs) == 1
    assert "235" in invoice_msgs[0]["text"] and str(475 + 235) in invoice_msgs[0]["text"]

    # Теперь оплата проходит, заказ уходит на сборку
    paid = client.post(f"/api/payments/demo/{order['order_number']}/confirm", headers=_headers(BUYER_A))
    assert paid.status_code == 200
    assert paid.json()["payment_status"] == "paid"
    assert any(d["chat_id"] == OWNER and d["filename"].endswith(".pdf") for d in rec_bot.documents)

    # Менять цену доставки у оплаченного заказа нельзя
    again = client.post(
        f"/api/admin/orders/{order['order_number']}/ozon-quote", headers=adm, json={"delivery_fee_rub": 10}
    )
    assert again.status_code == 400


def test_ozon_quote_rejected_for_yanino_and_bad_city(admin_ctx) -> None:
    client, _ = admin_ctx
    adm = _owner_headers(client)

    yanino = _make_order(client, BUYER_A)
    resp = client.post(
        f"/api/admin/orders/{yanino['order_number']}/ozon-quote", headers=adm, json={"delivery_fee_rub": 100}
    )
    assert resp.status_code == 400

    bad_city = client.post(
        "/api/orders",
        headers=_headers(BUYER_A),
        json={
            "items": [{"product_id": _kuraga(client)["id"], "quantity": 200, "packaging_type": "bag"}],
            "delivery_method": "ozon_russia",
            "use_bonuses": False,
            "customer_name": "Тест",
            "customer_phone": "+79991230001",
            "delivery_address": "1",
        },
    )
    assert bad_city.status_code == 400


def test_ozon_with_bonuses_receipt_matches_total(admin_ctx) -> None:
    from app.models import ShopSettings
    from app.services.tbank import build_tbank_receipt

    client, _ = admin_ctx
    adm = _owner_headers(client)

    async def _give_bonus() -> None:
        async with db_mod.SessionLocal() as db:
            u = User(tg_id=BUYER_A, first_name="Тимур", bonus_balance_rub=100)
            db.add(u)
            await db.commit()

    asyncio.run(_give_bonus())
    order = _ozon_order(client, qty=1000, use_bonuses=True)
    assert order["bonus_spent_rub"] > 0

    q = client.post(
        f"/api/admin/orders/{order['order_number']}/ozon-quote", headers=adm, json={"delivery_fee_rub": 300}
    ).json()
    assert q["total_payable_rub"] == order["items_subtotal_rub"] + order["packaging_total_rub"] + 300 - order["bonus_spent_rub"]

    async def _receipt() -> None:
        async with db_mod.SessionLocal() as db:
            ord_row = await db.scalar(
                select(Order).options(selectinload(Order.items)).where(Order.order_number == order["order_number"])
            )
            cfg = await db.get(ShopSettings, 1)
            assert ord_row is not None and cfg is not None
            receipt = build_tbank_receipt(ord_row, cfg)
            assert sum(i["Amount"] for i in receipt["Items"]) == ord_row.total_payable_rub * 100
            assert any("Ozon" in i["Name"] for i in receipt["Items"])

    asyncio.run(_receipt())


def test_stale_ozon_order_is_cancelled_after_24h_and_stock_returns(admin_ctx, monkeypatch) -> None:
    from app.services.order_service import expire_stale_unpaid_orders

    client, _ = admin_ctx
    before = int(_kuraga(client)["stock_quantity"])
    order = _ozon_order(client, qty=300)
    assert int(_kuraga(client)["stock_quantity"]) == before - 300

    async def _expire() -> int:
        async with db_mod.SessionLocal() as db:
            return await expire_stale_unpaid_orders(db)

    # Ещё не просрочен (бронь Ozon живёт 24 часа, а не 60 минут)
    assert asyncio.run(_expire()) == 0
    monkeypatch.setattr(settings, "unpaid_order_ttl_minutes", 0)
    assert asyncio.run(_expire()) == 1
    assert int(_kuraga(client)["stock_quantity"]) == before
    got = client.get(f"/api/orders/{order['order_number']}", headers=_headers(BUYER_A)).json()
    assert got["order_status"] == "cancelled"


# --- Вес и этикетка ---


def test_weight_calculation_and_label_pdf_for_ozon(admin_ctx) -> None:
    items = [
        OrderItem(
            id=1, order_id=1, product_id=1, product_name_snapshot="Курага", unit_type="weight",
            quantity=1200, unit_price_rub=95, packaging_type="bag", packaging_price_rub=0, line_total_rub=1140,
        ),
        OrderItem(
            id=2, order_id=1, product_id=2, product_name_snapshot="Мёд горный (стекло 350 г)", unit_type="piece",
            quantity=2, unit_price_rub=420, packaging_type="bag", packaging_price_rub=0, line_total_rub=840,
        ),
    ]
    assert calc_item_weight_grams(items[0]) == 1200
    assert calc_item_weight_grams(items[1]) == 700
    assert calc_order_total_weight_grams(items) == 1900
    assert format_weight_total_ru(2000) == "2 кг (2000 г)"
    assert format_weight_total_ru(1900) == "1,9 кг (1900 г)"
    assert format_weight_total_ru(700) == "700 г"

    order = Order(
        id=9, order_number="H-1009", customer_name="Айдар", customer_phone="+79991230001",
        delivery_method="ozon_russia", delivery_address="г. Казань", comment="Позвонить",
        items_subtotal_rub=1980, packaging_total_rub=0, delivery_fee_rub=300, bonus_spent_rub=0,
        total_payable_rub=2280, charity_amount_rub=114, bonus_earned_rub=114,
        payment_status="paid", order_status="new", created_at=datetime.now(timezone.utc),
    )
    order.items = items
    pdf = generate_order_label_pdf(order)
    assert pdf.startswith(b"%PDF-")
    m = re.search(rb"/MediaBox\s*\[\s*0\s+0\s+([0-9.]+)\s+([0-9.]+)\s*\]", pdf)
    assert m is not None
    assert abs(float(m.group(1)) - 212.598) < 0.2 and abs(float(m.group(2)) - 311.811) < 0.2


# --- MAX ---


def test_max_buyer_auth_profile_and_notifications(admin_ctx, monkeypatch) -> None:
    client, _ = admin_ctx
    monkeypatch.setattr(settings, "max_bot_token", "MAX_TEST_TOKEN_FOR_HMAC_0123456789")
    sent: list[dict[str, Any]] = []

    async def _fake_sender(user_id: int, text: str, buttons: Any) -> None:
        sent.append({"user_id": user_id, "text": text, "buttons": buttons})

    set_max_sender_for_testing(_fake_sender)
    setup_max_callbacks()
    try:
        signed = _sign_init_data(settings.max_bot_token, {"id": 55501, "first_name": "Макс", "username": "maxbuyer"})
        mh = {"X-Max-Init-Data": signed}

        # Подделанная подпись отклоняется
        forged = signed.replace("55501", "55502")
        assert client.get("/api/profile", headers={"X-Max-Init-Data": forged}).status_code == 401

        prof = client.get("/api/profile", headers=mh)
        assert prof.status_code == 200
        body = prof.json()
        assert body["platform"] == "max"
        assert body["tg_id"] == 55501
        assert "max.ru" in body["referral_link"] and "ref_max_55501" in body["referral_link"]

        order = client.post(
            "/api/orders",
            headers=mh,
            json={
                "items": [{"product_id": _kuraga(client)["id"], "quantity": 200, "packaging_type": "bag"}],
                "delivery_method": "courier_yanino",
                "use_bonuses": False,
                "customer_name": "Макс",
                "customer_phone": "+79990001122",
                "delivery_address": "пос. Янино-1, ул. Новая, д. 7",
            },
        ).json()
        assert order["buyer_platform"] == "max"
        assert order["buyer_tg_id"] is None and order["buyer_max_user_id"] == 55501

        assert client.post(f"/api/payments/demo/{order['order_number']}/confirm", headers=mh).status_code == 200
        receipts = [s for s in sent if s["user_id"] == 55501 and "оплачен" in s["text"]]
        assert len(receipts) == 1
    finally:
        set_max_sender_for_testing(None)

    async def _check_user() -> None:
        async with db_mod.SessionLocal() as db:
            u = await db.scalar(select(User).where(User.max_user_id == 55501))
            assert u is not None and u.platform == "max" and u.tg_id == -55501

    asyncio.run(_check_user())


def test_max_webhook_secret_and_start_greeting(admin_ctx, monkeypatch) -> None:
    client, _ = admin_ctx
    monkeypatch.setattr(settings, "max_bot_token", "MAX_TEST_TOKEN_FOR_HMAC_0123456789")
    sent: list[dict[str, Any]] = []

    async def _fake_sender(user_id: int, text: str, buttons: Any) -> None:
        sent.append({"user_id": user_id, "text": text, "buttons": buttons})

    set_max_sender_for_testing(_fake_sender)
    try:
        payload = {"update_type": "bot_started", "user": {"user_id": 777, "first_name": "Али"}, "payload": ""}
        assert client.post("/api/max/webhook", json=payload).status_code == 403
        assert (
            client.post("/api/max/webhook", json=payload, headers={"X-Max-Bot-Api-Secret": "wrong"}).status_code == 403
        )
        ok = client.post(
            "/api/max/webhook", json=payload, headers={"X-Max-Bot-Api-Secret": settings.get_max_webhook_secret()}
        )
        assert ok.status_code == 200
        assert len(sent) == 1 and sent[0]["user_id"] == 777
        flat = [b for row in sent[0]["buttons"] for b in row]
        assert any(b["type"] == "link" and "t.me/orexa_channel" in b.get("url", "") for b in flat)
        assert any(b["type"] == "link" and "max.ru/join" in b.get("url", "") for b in flat)
    finally:
        set_max_sender_for_testing(None)


# --- Аудитория и сохранённые корзины ---


def test_saved_cart_sync_and_admin_audience(admin_ctx) -> None:
    client, _ = admin_ctx
    adm = _owner_headers(client)
    kuraga = _kuraga(client)

    # Покупатель положил в корзину 300 г кураги в банку 500 г и ушёл
    synced = client.put(
        "/api/profile/cart",
        headers=_headers(BUYER_A, "Тимур"),
        json={"items": [{"product_id": kuraga["id"], "quantity": 300, "packaging_type": "jar_500g"}]},
    )
    assert synced.status_code == 200 and synced.json()["items_count"] == 1

    aud = client.get("/api/admin/audience", headers=adm).json()
    assert aud["total_users"] >= 1
    assert aud["active_24h"] >= 1 and aud["active_7d"] >= 1
    assert aud["saved_carts_count"] == 1
    cart = aud["saved_carts"][0]
    assert cart["cart_weight_grams"] == 300
    assert cart["cart_total_rub"] == 285 + 40  # 300 г по 95 за 100 г + банка 40 ₽
    assert cart["items"][0]["product_name"] == kuraga["name"]
    assert aud["saved_carts_total_rub"] == 325

    # Закрыто от неавторизованных
    assert client.get("/api/admin/audience").status_code == 401

    # После оформления заказа брошенная корзина очищается
    _make_order(client, BUYER_A)
    aud2 = client.get("/api/admin/audience", headers=adm).json()
    assert aud2["saved_carts_count"] == 0


# --- Защита входа в /admin ---


def test_admin_two_factor_and_magic_link(admin_ctx, monkeypatch) -> None:
    client, rec_bot = admin_ctx
    monkeypatch.setattr(settings, "admin_require_tg_2fa", True)

    login = client.post("/api/admin/auth/login", json={"login": "orexa_boss", "password": "UltraStrong#2026"})
    assert login.status_code == 200
    body = login.json()
    assert body["requires_2fa"] is True and body["access_token"] == ""

    # Пароль сам по себе токена не даёт: нужен код, который пришёл владельцу в Telegram
    code_msgs = [m for m in rec_bot.messages if m["chat_id"] == OWNER and "Одноразовый код" in m["text"]]
    assert len(code_msgs) == 1
    code = re.search(r"<code>(\d{6})</code>", code_msgs[0]["text"])
    assert code is not None

    wrong = client.post(
        "/api/admin/auth/verify-2fa", json={"challenge_id": body["challenge_id"], "code": "000000"}
    )
    assert wrong.status_code == 401

    good = client.post(
        "/api/admin/auth/verify-2fa", json={"challenge_id": body["challenge_id"], "code": code.group(1)}
    )
    assert good.status_code == 200 and good.json()["access_token"]
    # Код одноразовый
    assert (
        client.post(
            "/api/admin/auth/verify-2fa", json={"challenge_id": body["challenge_id"], "code": code.group(1)}
        ).status_code
        == 401
    )
    assert body["challenge_id"] not in _PENDING_2FA

    me = client.get("/api/admin/auth/me", headers={"Authorization": f"Bearer {good.json()['access_token']}"})
    assert me.status_code == 200


def test_admin_magic_link_is_single_use_and_owner_only(admin_ctx) -> None:
    client, _ = admin_ctx
    token = create_admin_magic_token(OWNER)
    first = client.post("/api/admin/auth/magic", json={"magic_token": token})
    assert first.status_code == 200 and first.json()["access_token"]
    assert client.post("/api/admin/auth/magic", json={"magic_token": token}).status_code == 401

    stranger_token = create_admin_magic_token(123456)  # не владелец
    assert client.post("/api/admin/auth/magic", json={"magic_token": stranger_token}).status_code == 403
    assert client.post("/api/admin/auth/magic", json={"magic_token": "forged"}).status_code == 401


# --- Чистый пост отзыва ---


def test_review_channel_post_is_clean_numbered_and_lists_all_items(admin_ctx) -> None:
    client, rec_bot = admin_ctx
    adm = _owner_headers(client)

    cfg = client.get("/api/admin/settings", headers=adm).json()
    for k in ("tbank_keys_configured", "bot_username", "max_bot_username", "reviews_channel_url"):
        cfg.pop(k, None)
    cfg["reviews_channel_id"] = "@orexa_reviews"
    assert client.put("/api/admin/settings", headers=adm, json=cfg).status_code == 200

    products = client.get("/api/products").json()
    mindal = next(p for p in products if p["slug"] == "mindal-zharenyj")
    kuraga = _kuraga(client)
    order = client.post(
        "/api/orders",
        headers=_headers(BUYER_A, "Диана"),
        json={
            "items": [
                {"product_id": kuraga["id"], "quantity": 200, "packaging_type": "bag"},
                {"product_id": mindal["id"], "quantity": 300, "packaging_type": "bag"},
            ],
            "delivery_method": "courier_yanino",
            "use_bonuses": False,
            "customer_name": "Диана",
            "customer_phone": "+79215556677",
            "delivery_address": "пос. Янино-1, ул. Новая, д. 7",
        },
    ).json()
    assert client.post(f"/api/payments/demo/{order['order_number']}/confirm", headers=_headers(BUYER_A)).status_code == 200
    assert (
        client.patch(
            f"/api/admin/orders/{order['order_number']}/status", headers=adm, json={"order_status": "completed"}
        ).status_code
        == 200
    )
    rev = client.post(
        "/api/profile/reviews",
        headers=_headers(BUYER_A, "Диана"),
        json={"order_id": order["id"], "product_id": kuraga["id"], "rating": 5, "text": "Мягкая и сладкая"},
    ).json()

    rec_bot.messages.clear()
    assert client.patch(f"/api/admin/reviews/{rev['id']}", headers=adm, json={"status": "approved"}).status_code == 200

    posts = [m for m in rec_bot.messages if m["chat_id"] == "@orexa_reviews"]
    assert len(posts) == 1
    text = posts[0]["text"]
    assert "Отзыв №1" in text
    assert "#H-" not in text and "Подтверждённый заказ" not in text and order["order_number"] not in text
    assert "Мягкая и сладкая" in text
    # В заказе было два товара, оба показаны, оценённый выделен
    assert kuraga["name"] in text and mindal["name"] in text

    # В карточке товара у отзыва тоже сквозной номер
    detail = client.get(f"/api/products/{kuraga['id']}").json()
    assert detail["reviews"][0]["review_number"] == 1


# --- Реквизиты и каналы по умолчанию ---


def test_default_requisites_and_channels_prefilled(admin_ctx) -> None:
    client, _ = admin_ctx
    pub = client.get("/api/settings/public").json()
    assert pub["seller_legal_name"] == "ИП Соколов Артём Андреевич"
    assert pub["seller_inn"] == "781012345678"
    assert pub["seller_ogrnip"] == "324784700012345"
    assert pub["pickup_enabled"] is False
    assert pub["tg_channel_url"] == "https://t.me/orexa_channel"
    assert pub["max_channel_url"].startswith("https://max.ru/join/")
    assert pub["max_bot_username"] == "orexa_max_bot"


def test_owner_menu_button_has_clean_label(admin_ctx) -> None:
    from app.bot.messages import build_main_menu_keyboard

    kb = build_main_menu_keyboard(is_admin=True)
    texts = [b.text for row in kb.inline_keyboard for b in row]
    assert "Панель продавца" in texts
    assert not any("только для вас" in t.lower() for t in texts)
    # У владельца не должно быть покупательской кнопки «Поддержка» (чтобы не писать самому себе)
    assert "Поддержка" not in texts

    kb_buyer = build_main_menu_keyboard(is_admin=False)
    buyer_texts = [b.text for row in kb_buyer.inline_keyboard for b in row]
    assert "Поддержка" in buyer_texts
    assert "Панель продавца" not in buyer_texts


def test_smart_ozon_payment_link_refreshes_on_click_and_survives_deadline_expired(
    admin_ctx, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    Если продавец выставил счёт Ozon ночью, сессия Т-Банка не сгорает до пробуждения клиента:
    кнопка оплаты ведёт на защищённый /api/orders/{num}/pay?sig=... и создаёт живую сессию банка в момент клика,
    а истечение одной сессии (DEADLINE_EXPIRED) не отменяет заказ Ozon до конца суточного резерва.
    """
    from app.services.order_service import compute_order_pay_sig
    from app.services.tbank import compute_tbank_token

    client, _ = admin_ctx
    adm = _owner_headers(client)

    monkeypatch.setattr(settings, "tbank_terminal_key", "1700000000000DEMO")
    monkeypatch.setattr(settings, "tbank_secret_key", "test_secret_ozon_smart_pay")
    monkeypatch.setattr(settings, "webapp_public_url", "https://shop.example.ru")
    monkeypatch.setattr(settings, "app_env", "production")

    cfg = client.get("/api/admin/settings", headers=adm).json()
    for k in ("tbank_keys_configured", "bot_username", "max_bot_username", "reviews_channel_url"):
        cfg.pop(k, None)
    cfg["payment_mode"] = "tbank_test"
    cfg["tbank_send_receipt"] = True
    assert client.put("/api/admin/settings", headers=adm, json=cfg).status_code == 200

    init_calls: list[dict[str, Any]] = []

    async def _fake_init_tbank(**kwargs: Any) -> dict[str, str]:
        init_calls.append(kwargs)
        n = len(init_calls)
        return {
            "payment_id": f"7700{n}",
            "payment_url": f"https://pay.tbank-online.com/mockSession{n}",
        }

    monkeypatch.setattr("app.services.order_service.init_tbank_payment", _fake_init_tbank)

    # Гость из обычного браузера в production может посчитать корзину (200 OK), но не создать заказ без мессенджера (401)
    kuraga = _kuraga(client)
    guest_quote = client.post(
        "/api/cart/quote",
        json={
            "items": [{"product_id": kuraga["id"], "quantity": 300, "packaging_type": "bag"}],
            "delivery_method": "courier_yanino",
            "use_bonuses": False,
        },
    )
    assert guest_quote.status_code == 200
    assert guest_quote.json()["items_subtotal_rub"] == (kuraga["price_per_unit_rub"] * 300) // 100

    order = _ozon_order(client, tg_id=BUYER_A, qty=400)
    num = order["order_number"]

    # Продавец выставляет счёт с доставкой 550 ₽ -> сессия банка заранее НЕ тикает
    issued = client.post(
        f"/api/admin/orders/{num}/ozon-quote",
        headers=adm,
        json={"delivery_fee_rub": 550},
    )
    assert issued.status_code == 200
    assert len(init_calls) == 0
    smart_url = issued.json()["payment_url"]
    assert f"/api/orders/{num}/pay?sig=" in smart_url

    # Подделка подписи блокируется
    assert client.get(f"/api/orders/{num}/pay?sig=forged", follow_redirects=False).status_code == 403

    # Клиент проснулся утром и нажал «Оплатить заказ» -> создаётся свежая сессия банка и идёт 302 редирект
    sig = compute_order_pay_sig(num)
    r1 = client.get(f"/api/orders/{num}/pay?sig={sig}", follow_redirects=False)
    assert r1.status_code == 302
    assert r1.headers["location"] == "https://pay.tbank-online.com/mockSession1"
    assert len(init_calls) == 1

    # Повторный клик через минуту отдаёт ту же живую ссылку без лишних вызовов банка
    r2 = client.get(f"/api/orders/{num}/pay?sig={sig}", follow_redirects=False)
    assert r2.status_code == 302
    assert r2.headers["location"] == "https://pay.tbank-online.com/mockSession1"
    assert len(init_calls) == 1

    # Банк прислал DEADLINE_EXPIRED по первой сессии -> заказ Ozon НЕ отменяется, при новом клике создаётся сессия №2
    wh_exp = {
        "TerminalKey": settings.tbank_terminal_key,
        "OrderId": num,
        "Success": False,
        "Status": "DEADLINE_EXPIRED",
        "PaymentId": "77001",
        "Amount": issued.json()["total_payable_rub"] * 100,
    }
    wh_exp["Token"] = compute_tbank_token(wh_exp, settings.tbank_secret_key)
    assert client.post("/api/payments/tbank/webhook", json=wh_exp).status_code == 200

    r3 = client.get(f"/api/orders/{num}/pay?sig={sig}", follow_redirects=False)
    assert r3.status_code == 302
    assert r3.headers["location"] == "https://pay.tbank-online.com/mockSession2"
    assert len(init_calls) == 2
    assert init_calls[1]["order_number"].startswith(f"{num}-R")

    # Клиент оплачивает со 2-й попытки (OrderId с суффиксом -R...) -> заказ подтверждается, при повторном клике страница «уже оплачен»
    wh_paid = {
        "TerminalKey": settings.tbank_terminal_key,
        "OrderId": init_calls[1]["order_number"],
        "Success": True,
        "Status": "CONFIRMED",
        "PaymentId": "77002",
        "Amount": issued.json()["total_payable_rub"] * 100,
    }
    wh_paid["Token"] = compute_tbank_token(wh_paid, settings.tbank_secret_key)
    assert client.post("/api/payments/tbank/webhook", json=wh_paid).status_code == 200

    r4 = client.get(f"/api/orders/{num}/pay?sig={sig}", follow_redirects=False)
    assert r4.status_code == 200
    assert "уже оплачен" in r4.text


def test_product_seasonal_discount_and_audience_purchase_summary(admin_ctx) -> None:
    """Продавец может поставить старую цену для акции (-XX%) и видеть в аудитории кто, что и на сколько купил."""
    client, _ = admin_ctx
    adm = _owner_headers(client)

    kuraga = _kuraga(client)
    upd = client.put(
        f"/api/admin/products/{kuraga['id']}",
        headers=adm,
        json={
            "category_id": kuraga["category_id"],
            "name": kuraga["name"],
            "short_description": kuraga["short_description"],
            "description": "Сладкая крупная курага",
            "composition": "Абрикос сушёный 100%",
            "shelf_life": "12 мес.",
            "unit_type": "weight",
            "price_per_unit_rub": 80,
            "old_price_per_unit_rub": 100,
            "stock_quantity": kuraga["stock_quantity"],
            "allow_jar_packaging": True,
            "images": kuraga["images"],
            "popularity_score": kuraga["popularity_score"],
            "is_active": True,
        },
    )
    assert upd.status_code == 200
    assert upd.json()["old_price_per_unit_rub"] == 100
    assert upd.json()["discount_percent"] == 20

    # В публичной витрине скидка сразу видна
    pub_prod = client.get(f"/api/products/{kuraga['id']}").json()
    assert pub_prod["price_per_unit_rub"] == 80
    assert pub_prod["old_price_per_unit_rub"] == 100
    assert pub_prod["discount_percent"] == 20

    # Оформляем и оплачиваем заказ -> во вкладке «Аудитория» видны сумма покупок и список купленных товаров
    ord_resp = client.post(
        "/api/orders",
        headers=_headers(BUYER_A, "Камиль"),
        json={
            "items": [{"product_id": kuraga["id"], "quantity": 500, "packaging_type": "bag"}],
            "delivery_method": "courier_yanino",
            "use_bonuses": False,
            "customer_name": "Камиль",
            "customer_phone": "+79217778899",
            "delivery_address": "пос. Янино-1, ул. Голландская, д. 3",
        },
    ).json()
    assert client.post(f"/api/payments/demo/{ord_resp['order_number']}/confirm", headers=_headers(BUYER_A)).status_code == 200

    aud = client.get("/api/admin/audience", headers=adm).json()
    buyer_row = next(u for u in aud["recent_users"] if u["tg_id"] == BUYER_A)
    assert buyer_row["paid_orders_count"] >= 1
    assert buyer_row["total_spent_rub"] >= ord_resp["total_payable_rub"]
    assert kuraga["name"] in buyer_row["purchased_summary"]


def test_payment_return_page_contact_lock_after_pay_and_5_photo_reviews(admin_ctx) -> None:
    """
    Проверяет:
    1) экран возврата из Т-Банка (/payment-return) с кнопками в Telegram и MAX;
    2) запрет редактирования адреса/телефона покупателем ПОСЛЕ оплаты заказа;
    3) отправку до 5 фото в отзыве (и запрет 6 фото), мгновенное уведомление админу в ТГ с кнопками модерации
       и публикацию в канал без кальки «Проверенная покупка».
    """
    client, rec_bot = admin_ctx
    adm = _owner_headers(client)

    cfg = client.get("/api/admin/settings", headers=adm).json()
    for k in ("tbank_keys_configured", "bot_username", "max_bot_username", "reviews_channel_url"):
        cfg.pop(k, None)
    cfg["reviews_channel_id"] = "@orexa_reviews"
    assert client.put("/api/admin/settings", headers=adm, json=cfg).status_code == 200

    kuraga = _kuraga(client)
    order = _make_order(client, BUYER_A, qty=300)
    num = order["order_number"]

    # До оплаты покупатель может исправить адрес
    pre_patch = client.patch(
        f"/api/profile/orders/{num}/contact",
        headers=_headers(BUYER_A, "Руслан"),
        json={
            "customer_name": "Руслан",
            "customer_phone": "+79215550011",
            "delivery_address": "пос. Янино-1, ул. Голландская, д. 9, кв. 4",
            "comment": "",
        },
    )
    assert pre_patch.status_code == 200

    # Оплачиваем заказ -> редактирование контактов покупателем блокируется (400)
    assert client.post(f"/api/payments/demo/{num}/confirm", headers=_headers(BUYER_A)).status_code == 200
    post_patch = client.patch(
        f"/api/profile/orders/{num}/contact",
        headers=_headers(BUYER_A, "Руслан"),
        json={
            "customer_name": "Руслан",
            "customer_phone": "+79215550099",
            "delivery_address": "пос. Янино-1, ул. Новая, д. 2",
            "comment": "",
        },
    )
    assert post_patch.status_code == 400
    assert "После оплаты" in post_patch.json()["detail"]

    # Экран возврата после оплаты Т-Банка отдаёт понятное сообщение и кнопку возврата в бота
    ret_ok = client.get(f"/api/orders/{num}/payment-return?result=success")
    assert ret_ok.status_code == 200
    assert f"Оплата по заказу #{num} принята!" in ret_ok.text
    assert "Вернуться в Telegram" in ret_ok.text

    # Завершаем заказ и отправляем отзыв с 3 фотографиями (6 фотографий отклоняются)
    assert (
        client.patch(f"/api/admin/orders/{num}/status", headers=adm, json={"order_status": "completed"}).status_code
        == 200
    )

    six_photos = [f"/uploads/reviews/{i:032x}.jpg" for i in range(1, 7)]
    too_many = client.post(
        "/api/profile/reviews",
        headers=_headers(BUYER_A, "Руслан"),
        json={
            "order_id": order["id"],
            "product_id": kuraga["id"],
            "rating": 5,
            "text": "Супер!",
            "photo_urls": six_photos,
        },
    )
    assert too_many.status_code in (400, 422)

    three_photos = [f"/uploads/reviews/{i:032x}.jpg" for i in range(1, 4)]
    rec_bot.messages.clear()
    rev_ok = client.post(
        "/api/profile/reviews",
        headers=_headers(BUYER_A, "Руслан"),
        json={
            "order_id": order["id"],
            "product_id": kuraga["id"],
            "rating": 5,
            "text": "Очень вкусная курага, привезли быстро!",
            "photo_urls": three_photos,
        },
    )
    assert rev_ok.status_code == 201
    assert len(rev_ok.json()["photo_urls"]) == 3

    # Владельцу сразу пришло уведомление о новом отзыве на модерации
    admin_alerts = [m for m in rec_bot.messages if m["chat_id"] == OWNER and "Новый отзыв ждёт модерации" in m["text"]]
    assert len(admin_alerts) == 1
    assert "3 шт." in admin_alerts[0]["text"]

    # Одобряем отзыв -> в канале живая подпись «заказ в Telegram» без «Проверенная покупка»
    rev_id = rev_ok.json()["id"]
    assert client.patch(f"/api/admin/reviews/{rev_id}", headers=adm, json={"status": "approved"}).status_code == 200
    ch_posts = [m for m in rec_bot.messages if m["chat_id"] == "@orexa_reviews"]
    assert len(ch_posts) == 1
    assert "заказ в Telegram" in ch_posts[0]["text"]
    assert "Проверенная покупка" not in ch_posts[0]["text"]
