import asyncio
import hashlib
import hmac
import json
import time
from typing import Any
from urllib.parse import urlencode

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.bot.messages import build_main_menu_keyboard
from app.bot.runner import set_bot_for_testing, setup_bot_callbacks
from app.config import settings
import app.database as db_mod
from app.database import Base, create_db_engine, get_db
from app.main import app
from app.models import Product, User
from app.seed import seed_initial_data
from app.services.order_service import cancel_order, get_or_register_tg_user, update_order_status
from app.services.tbank import compute_tbank_token


class FakeTelegramBot:
    def __init__(self) -> None:
        self.messages: list[dict[str, Any]] = []
        self.documents: list[dict[str, Any]] = []

    async def send_message(self, chat_id: int, text: str, **kwargs: Any) -> None:
        self.messages.append({"chat_id": chat_id, "text": text, **kwargs})

    async def send_document(self, chat_id: int, document: Any, caption: str = "", **kwargs: Any) -> None:
        self.documents.append(
            {
                "chat_id": chat_id,
                "filename": document.filename,
                "data": document.data,
                "caption": caption,
            }
        )


def _sign_init_data(bot_token: str, user_dict: dict, start_param: str | None = None) -> str:
    params = {
        "auth_date": str(int(time.time())),
        "query_id": "AAHdF6IQAAAAAN0XohDhrOrc",
        "user": json.dumps(user_dict, separators=(",", ":"), ensure_ascii=False),
    }
    if start_param:
        params["start_param"] = start_param
    check_str = "\n".join(f"{k}={v}" for k, v in sorted(params.items()))
    secret_key = hmac.new(b"WebAppData", bot_token.encode("utf-8"), hashlib.sha256).digest()
    params["hash"] = hmac.new(secret_key, check_str.encode("utf-8"), hashlib.sha256).hexdigest()
    return urlencode(params)


@pytest.fixture()
def bot_ctx(tmp_path, monkeypatch):
    test_db_path = tmp_path / "test_bot.db"
    test_engine = create_db_engine(f"sqlite+aiosqlite:///{test_db_path}")
    TestSession = async_sessionmaker(test_engine, expire_on_commit=False, class_=AsyncSession)

    fake_bot = FakeTelegramBot()
    setup_bot_callbacks()
    set_bot_for_testing(fake_bot)  # type: ignore[arg-type]

    monkeypatch.setattr(db_mod, "SessionLocal", TestSession)
    monkeypatch.setattr(settings, "app_env", "production")
    monkeypatch.setattr(settings, "allow_demo_payments", True)
    monkeypatch.setattr(settings, "admin_password", "AuditTestPass!2026")
    monkeypatch.setattr(settings, "jwt_secret_key", "audit-test-jwt-secret-key-0123456789abcdef")
    monkeypatch.setattr(settings, "enable_bot_polling", False)
    monkeypatch.setattr(settings, "bot_token", "123456:BOT_HMAC_TOKEN")
    monkeypatch.setattr(settings, "admin_tg_ids", [7042428913])
    monkeypatch.setattr(settings, "tbank_terminal_key", "1700000000DEMO")
    monkeypatch.setattr(settings, "tbank_secret_key", "BotTestSecretKey99")

    async def _init():
        async with test_engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with TestSession() as session:
            await seed_initial_data(session)

    asyncio.run(_init())
    # После старта TestClient прописываем тестовый bot_token для HMAC
    async def override_get_db():
        async with TestSession() as session:
            yield session

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as tc:
        monkeypatch.setattr(settings, "bot_token", "123456:BOT_HMAC_TOKEN")
        set_bot_for_testing(fake_bot)  # type: ignore[arg-type]
        yield tc, TestSession, fake_bot

    set_bot_for_testing(None)
    app.dependency_overrides.clear()
    asyncio.run(test_engine.dispose())


def test_localhost_vs_https_webapp_button_safety(monkeypatch) -> None:
    monkeypatch.setattr(settings, "app_env", "production")
    monkeypatch.setattr(settings, "allow_demo_payments", True)
    monkeypatch.setattr(settings, "admin_password", "AuditTestPass!2026")
    monkeypatch.setattr(settings, "jwt_secret_key", "audit-test-jwt-secret-key-0123456789abcdef")
    # На http://localhost кнопка WebAppInfo не создаётся, чтобы Telegram API не падал с Wrong HTTP URL
    monkeypatch.setattr(settings, "webapp_public_url", "http://localhost:5173")
    kb_local = build_main_menu_keyboard()
    flat_local = [btn for row in kb_local.inline_keyboard for btn in row]
    assert all(btn.web_app is None for btn in flat_local)
    # И никаких админских кнопок в меню покупателя!
    assert all("админ" not in btn.text.lower() for btn in flat_local)

    # На боевом https:// домене кнопка WebAppInfo автоматически появляется первой строкой
    monkeypatch.setattr(settings, "webapp_public_url", "https://shop.example.ru")
    kb_prod = build_main_menu_keyboard()
    assert kb_prod.inline_keyboard[0][0].web_app is not None
    assert kb_prod.inline_keyboard[0][0].web_app.url == "https://shop.example.ru"


def test_referral_antifraud_and_bot_notifications_with_pdf(bot_ctx) -> None:
    client, TestSession, fake_bot = bot_ctx

    async def _register_users():
        async with TestSession() as db:
            # 1. Саморефералка (пригласил сам себя) не даёт бонус
            inviter, self_bonus = await get_or_register_tg_user(
                db, tg_id=5001, first_name="Ибрагим", ref_inviter_tg_id=5001
            )
            assert self_bonus == 0
            assert inviter.bonus_balance_rub == 0

            # 2. Новый друг по ссылке ref_5001 получает +100 приветственных баллов ровно 1 раз
            friend, welcome = await get_or_register_tg_user(
                db, tg_id=5002, first_name="Камиль", ref_inviter_tg_id=5001
            )
            assert welcome == 100
            assert friend.bonus_balance_rub == 100

            # Повторный переход по /start ref_5001 не начисляет баллы второй раз
            _, welcome_again = await get_or_register_tg_user(
                db, tg_id=5002, first_name="Камиль", ref_inviter_tg_id=5001
            )
            assert welcome_again == 0

    asyncio.run(_register_users())

    friend_headers = {"X-Telegram-Init-Data": _sign_init_data(settings.bot_token, {"id": 5002, "first_name": "Камиль"})}
    kuraga = next(p for p in client.get("/api/products").json() if p["slug"] == "kuraga-korolevskaya")

    # Камиль заказывает 800 г кураги (760 ₽) в пакете и списывает 100 приветственных баллов -> 660 ₽ к оплате
    order = client.post(
        "/api/orders",
        headers=friend_headers,
        json={
            "items": [{"product_id": kuraga["id"], "quantity": 800, "packaging_type": "bag"}],
            "delivery_method": "courier_yanino",
            "use_bonuses": True,
            "customer_name": "Камиль",
            "customer_phone": "+79990005566",
            "delivery_address": "пос. Янино-1, ул. Новая, д. 11, кв. 9",
        },
    ).json()

    # Приходит вебхук оплаты от Т-Банка
    wh = {
        "TerminalKey": settings.tbank_terminal_key,
        "OrderId": order["order_number"],
        "Success": True,
        "Status": "CONFIRMED",
        "PaymentId": 112233,
        "Amount": 66000,
    }
    wh["Token"] = compute_tbank_token(wh, settings.tbank_secret_key)
    assert client.post("/api/payments/tbank/webhook", json=wh).status_code == 200

    # Проверяем, что бот отправил:
    # 1) чек покупателю (5002),
    # 2) карточку сборки владельцу (7042428913),
    # 3) PDF-файл термоэтикетки 75×110 мм владельцу (7042428913)!
    buyer_msgs = [m for m in fake_bot.messages if m["chat_id"] == 5002]
    admin_msgs = [m for m in fake_bot.messages if m["chat_id"] == 7042428913]
    assert len(buyer_msgs) == 1
    assert "благотворительность" in buyer_msgs[0]["text"]
    assert len(admin_msgs) == 1
    assert len(fake_bot.documents) == 1
    assert fake_bot.documents[0]["chat_id"] == 7042428913
    assert fake_bot.documents[0]["filename"] == f"orexa_label_{order['order_number']}.pdf"
    assert fake_bot.documents[0]["data"].startswith(b"%PDF-")

    # Продавец меняет статус на «На сборке» и «Доставлен» -> покупатель получает оба пуш-уведомления в ТГ
    async def _advance_statuses():
        async with TestSession() as db:
            await update_order_status(db, order["order_number"], "assembling")
            await update_order_status(db, order["order_number"], "completed")

    asyncio.run(_advance_statuses())
    buyer_msgs_after = [m for m in fake_bot.messages if m["chat_id"] == 5002]
    assert len(buyer_msgs_after) == 3
    assert "на сборке" in buyer_msgs_after[1]["text"]
    assert "доставлен" in buyer_msgs_after[2]["text"]


def test_order_cancellation_restores_stock_and_refunds_bonuses(bot_ctx) -> None:
    client, TestSession, _ = bot_ctx

    async def _give_user_bonuses():
        async with TestSession() as db:
            u = User(tg_id=6001, first_name="Тимур", bonus_balance_rub=150)
            db.add(u)
            await db.commit()

    asyncio.run(_give_user_bonuses())
    headers = {"X-Telegram-Init-Data": _sign_init_data(settings.bot_token, {"id": 6001, "first_name": "Тимур"})}

    mango_before = client.get("/api/products/mango-naturalnoe-bez-sahara").json()
    initial_stock = mango_before["stock_quantity"]  # 6000 г

    # Оформляем заказ на 1000 г манго (1100 ₽) и списываем 150 баллов
    order = client.post(
        "/api/orders",
        headers=headers,
        json={
            "items": [{"product_id": mango_before["id"], "quantity": 1000, "packaging_type": "bag"}],
            "delivery_method": "courier_yanino",
            "use_bonuses": True,
            "customer_name": "Тимур",
            "customer_phone": "+79998887766",
            "delivery_address": "пос. Янино-1, ул. Шоссейная, д. 14",
        },
    ).json()
    assert order["bonus_spent_rub"] == 150
    assert client.get("/api/products/mango-naturalnoe-bez-sahara").json()["stock_quantity"] == initial_stock - 1000

    # Банк присылает REJECTED (оплата отклонена / истекла) -> склад и баллы обязаны вернуться 1 в 1!
    wh_rej = {
        "TerminalKey": settings.tbank_terminal_key,
        "OrderId": order["order_number"],
        "Success": False,
        "Status": "REJECTED",
        "PaymentId": 998877,
        "Amount": 95000,
    }
    wh_rej["Token"] = compute_tbank_token(wh_rej, settings.tbank_secret_key)
    assert client.post("/api/payments/tbank/webhook", json=wh_rej).status_code == 200

    # Повторная отмена идемпотентна (не прибавляет лишние граммы или баллы!)
    asyncio.run(self_safe_cancel(TestSession, order["order_number"]))

    assert client.get("/api/products/mango-naturalnoe-bez-sahara").json()["stock_quantity"] == initial_stock

    async def _check_refunded_balance():
        async with TestSession() as db:
            u = await db.scalar(select(User).where(User.tg_id == 6001))
            assert u is not None
            assert u.bonus_balance_rub == 150

    asyncio.run(_check_refunded_balance())


async def self_safe_cancel(session_factory, order_number: str) -> None:
    async with session_factory() as db:
        await cancel_order(db, order_number, notify=False)
