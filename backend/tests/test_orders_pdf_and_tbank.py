import asyncio
import hashlib
import hmac
import json
import re
import time
from urllib.parse import urlencode

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import settings
from app.database import Base, create_db_engine, get_db
from app.main import app
from app.models import Product, User
from app.seed import seed_initial_data
from app.services.tbank import compute_tbank_token


def _sign_init_data(bot_token: str, user_dict: dict) -> str:
    params = {
        "auth_date": str(int(time.time())),
        "query_id": "AAHdF6IQAAAAAN0XohDhrOrc",
        "user": json.dumps(user_dict, separators=(",", ":"), ensure_ascii=False),
    }
    check_str = "\n".join(f"{k}={v}" for k, v in sorted(params.items()))
    secret_key = hmac.new(b"WebAppData", bot_token.encode("utf-8"), hashlib.sha256).digest()
    params["hash"] = hmac.new(secret_key, check_str.encode("utf-8"), hashlib.sha256).hexdigest()
    return urlencode(params)


@pytest.fixture()
def env_ctx(tmp_path, monkeypatch):
    test_db_path = tmp_path / "test_orders.db"
    test_engine = create_db_engine(f"sqlite+aiosqlite:///{test_db_path}")
    TestSession = async_sessionmaker(test_engine, expire_on_commit=False, class_=AsyncSession)

    monkeypatch.setattr(settings, "app_env", "production")

    monkeypatch.setattr(settings, "allow_demo_payments", True)

    monkeypatch.setattr(settings, "admin_password", "AuditTestPass!2026")

    monkeypatch.setattr(settings, "jwt_secret_key", "audit-test-jwt-secret-key-0123456789abcdef")
    monkeypatch.setattr(settings, "enable_bot_polling", False)
    monkeypatch.setattr(settings, "bot_token", "123456789:ORDERS_TEST_BOT_TOKEN")
    monkeypatch.setattr(settings, "admin_login", "owner")
    monkeypatch.setattr(settings, "admin_password", "OwnerPass!2026")
    monkeypatch.setattr(settings, "jwt_secret_key", "orders-jwt-secret-key-at-least-32-chars")
    monkeypatch.setattr(settings, "tbank_terminal_key", "1700000000DEMO")
    monkeypatch.setattr(settings, "tbank_secret_key", "TBankTestSecretPassword99")

    async def _setup():
        async with test_engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with TestSession() as session:
            await seed_initial_data(session)
            # Создаём пригласившего друга и приглашённого покупателя со стартовыми 100 баллами
            inviter = User(tg_id=1001, first_name="Ахмед", bonus_balance_rub=0)
            session.add(inviter)
            await session.flush()
            buyer = User(
                tg_id=2002,
                first_name="Мурад",
                referred_by_user_id=inviter.id,
                bonus_balance_rub=100,
            )
            session.add(buyer)
            await session.commit()

    asyncio.run(_setup())

    async def override_get_db():
        async with TestSession() as session:
            yield session

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as tc:
        yield tc, TestSession
    app.dependency_overrides.clear()
    asyncio.run(test_engine.dispose())


def test_cart_quote_weights_jars_delivery_charity_and_bonuses(env_ctx) -> None:
    client, _ = env_ctx
    buyer_headers = {"X-Telegram-Init-Data": _sign_init_data(settings.bot_token, {"id": 2002, "first_name": "Мурад"})}

    products = client.get("/api/products").json()
    kuraga = next(p for p in products if p["slug"] == "kuraga-korolevskaya")  # 95 ₽ / 100 г
    med = next(p for p in products if p["slug"] == "med-gornyj-raznotrave-350g")  # 420 ₽ / шт, без банки

    # 1. Вес не кратный 100 г отклоняется (400)
    bad_weight = client.post(
        "/api/cart/quote",
        headers=buyer_headers,
        json={"items": [{"product_id": kuraga["id"], "quantity": 250, "packaging_type": "bag"}]},
    )
    assert bad_weight.status_code == 400

    # 2. Заводской товар (мёд в стекле) нельзя пересыпать в пластиковую банку
    bad_jar = client.post(
        "/api/cart/quote",
        headers=buyer_headers,
        json={"items": [{"product_id": med["id"], "quantity": 1, "packaging_type": "jar_500g"}]},
    )
    assert bad_jar.status_code == 400

    # 3. Заказ меньше 700 ₽: 300 г кураги (285 ₽) + Банка 500 г (40 ₽) = 325 ₽ товаров + 150 ₽ доставка
    q_small = client.post(
        "/api/cart/quote",
        headers=buyer_headers,
        json={
            "items": [{"product_id": kuraga["id"], "quantity": 300, "packaging_type": "jar_500g"}],
            "delivery_method": "courier_yanino",
            "use_bonuses": False,
        },
    ).json()
    assert q_small["items_subtotal_rub"] == 285
    assert q_small["packaging_total_rub"] == 40
    assert q_small["goods_total_rub"] == 325
    assert q_small["delivery_fee_rub"] == 150
    assert q_small["amount_to_free_delivery_rub"] == 375
    assert q_small["total_payable_rub"] == 475
    assert q_small["charity_amount_rub"] == 23  # 5% от 475 ₽ (целочисленно)

    # 4. Заказ >= 700 ₽: 1200 г кураги (1140 ₽) в банках по 1 кг -> 2 банки × 50 ₽ = 100 ₽, доставка 0 ₽, списание 100 баллов
    q_free = client.post(
        "/api/cart/quote",
        headers=buyer_headers,
        json={
            "items": [{"product_id": kuraga["id"], "quantity": 1200, "packaging_type": "jar_1kg"}],
            "delivery_method": "courier_yanino",
            "use_bonuses": True,
        },
    ).json()
    assert q_free["lines"][0]["packaging_units_count"] == 2
    assert q_free["packaging_total_rub"] == 100
    assert q_free["goods_total_rub"] == 1240
    assert q_free["delivery_fee_rub"] == 0
    assert q_free["bonus_spent_rub"] == 100
    assert q_free["total_payable_rub"] == 1140
    assert q_free["charity_amount_rub"] == 57  # 5% от 1140 ₽
    assert q_free["bonus_earned_rub"] == 57


def test_order_creation_stock_tbank_webhook_referral_and_pdf_75x110(env_ctx) -> None:
    client, TestSession = env_ctx
    buyer_headers = {"X-Telegram-Init-Data": _sign_init_data(settings.bot_token, {"id": 2002, "first_name": "Мурад"})}
    stranger_headers = {"X-Telegram-Init-Data": _sign_init_data(settings.bot_token, {"id": 3003, "first_name": "Чужой"})}

    products = client.get("/api/products").json()
    mindal = next(p for p in products if p["slug"] == "mindal-zharenyj")  # 115 ₽ / 100 г, остаток 7000 г

    # Создаём заказ на 600 г миндаля (690 ₽) + Банка 1 кг (50 ₽) = 740 ₽ (бесплатная доставка!), списываем 100 баллов -> 640 ₽
    created_resp = client.post(
        "/api/orders",
        headers=buyer_headers,
        json={
            "items": [{"product_id": mindal["id"], "quantity": 600, "packaging_type": "jar_1kg"}],
            "delivery_method": "courier_yanino",
            "use_bonuses": True,
            "customer_name": "Тимур Соколов",
            "customer_phone": "+79991234567",
            "delivery_address": "пос. Янино-1, ул. Голландская, д. 5, кв. 42",
            "comment": "Домофон 42",
        },
    )
    assert created_resp.status_code == 201
    order = created_resp.json()
    assert order["order_number"] == "H-1001"
    assert order["total_payable_rub"] == 640
    assert order["payment_status"] == "pending"

    # Чужой покупатель не может просмотреть чужой заказ (403)
    assert client.get(f"/api/orders/{order['order_number']}", headers=stranger_headers).status_code == 403

    # Проверяем, что со склада списалось ровно 600 г (7000 -> 6400 г)
    mindal_after = client.get("/api/products/mindal-zharenyj").json()
    assert mindal_after["stock_quantity"] == 6400

    # Поддельный вебхук Т-Банка без верного Token отклоняется (403)
    bad_wh = client.post(
        "/api/payments/tbank/webhook",
        json={"TerminalKey": settings.tbank_terminal_key, "OrderId": "H-1001", "Status": "CONFIRMED", "Token": "fake"},
    )
    assert bad_wh.status_code == 403

    # Валидный подписанный вебхук Т-Банка переводит заказ в paid, возвращает ровно "OK" и идемпотентен при повторе
    wh_payload = {
        "TerminalKey": settings.tbank_terminal_key,
        "OrderId": "H-1001",
        "Success": True,
        "Status": "CONFIRMED",
        "PaymentId": 987654321,
        "Amount": 64000,
    }
    wh_payload["Token"] = compute_tbank_token(wh_payload, settings.tbank_secret_key)

    ok_wh = client.post("/api/payments/tbank/webhook", json=wh_payload)
    assert ok_wh.status_code == 200
    assert ok_wh.text == "OK"

    # Повторная доставка того же вебхука не дублирует баллы
    ok_wh_dup = client.post("/api/payments/tbank/webhook", json=wh_payload)
    assert ok_wh_dup.status_code == 200
    assert ok_wh_dup.text == "OK"

    # Проверяем балансы покупателя (0 + 32 кэшбэк = 32 ₽, благотворительность = 32 ₽) и пригласившего друга (+100 ₽)
    async def _check_users():
        async with TestSession() as session:
            inviter = await session.scalar(select(User).where(User.tg_id == 1001))
            buyer = await session.scalar(select(User).where(User.tg_id == 2002))
            assert inviter is not None and buyer is not None
            assert buyer.bonus_balance_rub == 32
            assert buyer.charity_total_rub == 32
            assert inviter.bonus_balance_rub == 100

    asyncio.run(_check_users())

    # Скачиваем PDF-термоэтикетку 75×110 мм от имени администратора
    admin_token = client.post(
        "/api/admin/auth/login",
        json={"login": "owner", "password": "OwnerPass!2026"},
    ).json()["access_token"]

    # Обычный запрос без токена админа к этикетке заблокирован (401)
    assert client.get(f"/api/admin/orders/{order['id']}/label.pdf").status_code == 401

    pdf_resp = client.get(
        f"/api/admin/orders/{order['id']}/label.pdf",
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert pdf_resp.status_code == 200
    assert pdf_resp.headers["content-type"] == "application/pdf"
    raw_pdf = pdf_resp.content
    assert raw_pdf.startswith(b"%PDF-")

    # Проверяем точный размер страницы в пунктах: 75 мм ≈ 212.598 pt, 110 мм ≈ 311.811 pt
    m = re.search(rb"/MediaBox\s*\[\s*0\s+0\s+([0-9.]+)\s+([0-9.]+)\s*\]", raw_pdf)
    assert m is not None
    width_pt, height_pt = float(m.group(1)), float(m.group(2))
    assert abs(width_pt - 212.598) < 0.2
    assert abs(height_pt - 311.811) < 0.2


def test_multipage_label_pdf_does_not_truncate_large_orders(env_ctx) -> None:
    _, TestSession = env_ctx
    from datetime import datetime, timezone
    from app.models import Order, OrderItem
    from app.services.label_pdf import generate_order_label_pdf

    fake_order = Order(
        id=55,
        order_number="H-1055",
        customer_name="Иван Петров",
        customer_phone="+79210001122",
        delivery_method="courier_yanino",
        delivery_address="Ленинградская обл., пос. Янино-1, ул. Шоссейная, д. 48, корп. 2, кв. 115",
        comment="Позвонить за 15 минут до приезда",
        items_subtotal_rub=8500,
        packaging_total_rub=300,
        delivery_fee_rub=0,
        bonus_spent_rub=0,
        total_payable_rub=8800,
        charity_amount_rub=440,
        bonus_earned_rub=440,
        payment_status="paid",
        order_status="new",
        created_at=datetime.now(timezone.utc),
    )
    fake_order.items = [
        OrderItem(
            id=i,
            order_id=55,
            product_id=1,
            product_name_snapshot=f"Позиция сборки №{i} — Орехи и сухофрукты отборные",
            unit_type="weight",
            quantity=300,
            unit_price_rub=100,
            packaging_type="jar_500g" if i % 2 == 0 else "bag",
            packaging_price_rub=40 if i % 2 == 0 else 0,
            line_total_rub=340 if i % 2 == 0 else 300,
        )
        for i in range(1, 16)
    ]

    pdf_bytes = generate_order_label_pdf(fake_order)
    assert pdf_bytes.startswith(b"%PDF-")
    # 15 позиций физически не помещаются на один стикер 75×110 мм -> должно быть минимум 2 страницы (/Type /Page)
    page_count = len(re.findall(rb"/Type\s*/Page\b", pdf_bytes))
    assert page_count >= 2
