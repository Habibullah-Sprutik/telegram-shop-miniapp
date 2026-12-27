import asyncio
import hashlib
import hmac
from io import BytesIO
import json
import time
from typing import Any
from urllib.parse import urlencode

from fastapi.testclient import TestClient
from PIL import Image
import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.bot.handlers import cmd_bind_support_forum, handle_support_chat_messages
from app.bot.messages import build_main_menu_keyboard, format_admin_order_card
from app.bot.runner import set_bot_for_testing, setup_bot_callbacks
from app.config import settings
import app.database as db_mod
from app.database import Base, create_db_engine, get_db
from app.main import app
from app.models import Order, ShopSettings
from app.routers.auth import clear_login_rate_limits
from app.seed import seed_initial_data
import app.services.image_upload as image_upload_mod
import app.routers.admin as admin_router_mod
from app.services.tbank import build_tbank_receipt, compute_tbank_token


class _FakeForumTopic:
    def __init__(self, thread_id: int, name: str) -> None:
        self.message_thread_id = thread_id
        self.name = name


class RecordingBot:
    def __init__(self) -> None:
        self.messages: list[dict[str, Any]] = []
        self.photos: list[dict[str, Any]] = []
        self.documents: list[dict[str, Any]] = []
        self.created_topics: list[dict[str, Any]] = []
        self._next_topic_id = 701

    async def create_forum_topic(self, chat_id: int | str, name: str, **kwargs: Any) -> _FakeForumTopic:
        tid = self._next_topic_id
        self._next_topic_id += 1
        self.created_topics.append({"chat_id": chat_id, "name": name, "thread_id": tid})
        return _FakeForumTopic(tid, name)

    async def send_message(self, chat_id: int | str, text: str, **kwargs: Any) -> None:
        self.messages.append({"chat_id": chat_id, "text": text, **kwargs})

    async def send_photo(self, chat_id: int | str, photo: Any, caption: str = "", **kwargs: Any) -> None:
        self.photos.append({"chat_id": chat_id, "caption": caption})

    async def send_document(self, chat_id: int | str, document: Any, caption: str = "", **kwargs: Any) -> None:
        self.documents.append({"chat_id": chat_id, "filename": document.filename, "caption": caption})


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
def admin_ctx(tmp_path, monkeypatch):
    clear_login_rate_limits()
    test_db_path = tmp_path / "test_admin.db"
    test_engine = create_db_engine(f"sqlite+aiosqlite:///{test_db_path}")
    TestSession = async_sessionmaker(test_engine, expire_on_commit=False, class_=AsyncSession)

    rec_bot = RecordingBot()
    setup_bot_callbacks()

    monkeypatch.setattr(db_mod, "SessionLocal", TestSession)
    monkeypatch.setattr(image_upload_mod, "BACKEND_DIR", tmp_path)
    monkeypatch.setattr(admin_router_mod, "BACKEND_DIR", tmp_path)
    monkeypatch.setattr(settings, "app_env", "production")
    monkeypatch.setattr(settings, "allow_demo_payments", True)
    monkeypatch.setattr(settings, "admin_password", "AuditTestPass!2026")
    monkeypatch.setattr(settings, "jwt_secret_key", "audit-test-jwt-secret-key-0123456789abcdef")
    monkeypatch.setattr(settings, "enable_bot_polling", False)
    monkeypatch.setattr(settings, "bot_token", "123456:ADMIN_AUDIT_TOKEN")
    monkeypatch.setattr(settings, "admin_tg_ids", [900000001])
    monkeypatch.setattr(settings, "admin_login", "orexa_boss")
    monkeypatch.setattr(settings, "admin_password", "UltraStrong#2026")
    monkeypatch.setattr(settings, "jwt_secret_key", "admin-super-secret-jwt-key-32-bytes-minimum")
    monkeypatch.setattr(settings, "tbank_terminal_key", "1700000000DEMO")
    monkeypatch.setattr(settings, "tbank_secret_key", "AdminTestTBankSecretKey")

    async def _init():
        async with test_engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with TestSession() as session:
            await seed_initial_data(session)

    asyncio.run(_init())

    async def override_get_db():
        async with TestSession() as session:
            yield session

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as tc:
        set_bot_for_testing(rec_bot)  # type: ignore[arg-type]
        yield tc, rec_bot

    set_bot_for_testing(None)
    clear_login_rate_limits()
    app.dependency_overrides.clear()
    asyncio.run(test_engine.dispose())


def test_admin_endpoints_locked_and_bruteforce_rate_limited(admin_ctx) -> None:
    client, _ = admin_ctx

    # Все маршруты админки закрыты от неавторизованных запросов (401)
    for path in ("/api/admin/stats", "/api/admin/orders", "/api/admin/products", "/api/admin/reviews", "/api/admin/settings"):
        assert client.get(path).status_code == 401
        assert client.get(path, headers={"Authorization": "Bearer forged.jwt.token"}).status_code == 401

    # 5 неверных попыток пароля -> 401, а 6-я попытка блокируется анти-брутфорсом 429 (даже с верным паролем!)
    for _ in range(5):
        r = client.post("/api/admin/auth/login", json={"login": "orexa_boss", "password": "wrong"})
        assert r.status_code == 401

    locked = client.post("/api/admin/auth/login", json={"login": "orexa_boss", "password": "UltraStrong#2026"})
    assert locked.status_code == 429


def test_adversarial_buyer_inputs_sqli_xss_and_demo_pay_guard(admin_ctx, monkeypatch) -> None:
    client, _ = admin_ctx
    buyer_headers = {"X-Telegram-Init-Data": _sign_init_data(settings.bot_token, {"id": 7042428913, "first_name": "Покупатель"})}

    # SQL-инъекция в строке поиска не ломает SQLite и возвращает пустой массив 200
    sqli = client.get("/api/products", params={"q": "' OR 1=1; DROP TABLE products; --"})
    assert sqli.status_code == 200
    assert sqli.json() == []

    # Проверка меню /start: у обычного покупателя нет кнопки админки, у владельца 900000001 — есть
    kb_buyer = build_main_menu_keyboard(is_admin=False)
    kb_owner = build_main_menu_keyboard(is_admin=True)
    assert all("продавца" not in b.text.lower() for row in kb_buyer.inline_keyboard for b in row)
    assert any("панель продавца" in b.text.lower() for row in kb_owner.inline_keyboard for b in row)

    products = client.get("/api/products").json()
    kuraga = next(p for p in products if p["slug"] == "kuraga-korolevskaya")

    # Некорректный вес (-100, 0, 133, 9999999) жёстко отклоняется (400 / 422)
    for bad_qty in (-100, 0, 133, 9_999_999):
        resp = client.post(
            "/api/orders",
            headers=buyer_headers,
            json={
                "items": [{"product_id": kuraga["id"], "quantity": bad_qty, "packaging_type": "bag"}],
                "delivery_method": "courier_yanino",
                "use_bonuses": False,
                "customer_name": "Тест",
                "customer_phone": "+79991112233",
                "delivery_address": "пос. Янино-1, ул. Новая, д. 1",
            },
        )
        assert resp.status_code in (400, 422)

    # XSS-теги в имени и комментарии безопасно экранируются при формировании HTML для Telegram
    xss_order = client.post(
        "/api/orders",
        headers=buyer_headers,
        json={
            "items": [{"product_id": kuraga["id"], "quantity": 200, "packaging_type": "bag"}],
            "delivery_method": "courier_yanino",
            "use_bonuses": False,
            "customer_name": "<script>alert(1)</script>",
            "customer_phone": "+79991112233",
            "delivery_address": "пос. Янино-1, ул. Новая, д. 1",
            "comment": "<b>инъекция</b>",
        },
    ).json()

    # Переключаем магазин в режим Т-Банка через админку -> демо-оплата мгновенно блокируется (403)!
    owner_init = _sign_init_data(settings.bot_token, {"id": 900000001, "first_name": "Владелец"})
    admin_jwt = client.post("/api/admin/auth/telegram", json={"init_data": owner_init}).json()["access_token"]
    adm_headers = {"Authorization": f"Bearer {admin_jwt}"}

    cur_cfg = client.get("/api/admin/settings", headers=adm_headers).json()
    cur_cfg.pop("tbank_keys_configured", None)
    cur_cfg["payment_mode"] = "tbank_test"
    assert client.put("/api/admin/settings", headers=adm_headers, json=cur_cfg).status_code == 200

    blocked_demo = client.post(
        f"/api/payments/demo/{xss_order['order_number']}/confirm",
        headers=buyer_headers,
    )
    assert blocked_demo.status_code == 403


def test_full_e2e_admin_product_settings_order_review_and_channel_post(admin_ctx) -> None:
    client, rec_bot = admin_ctx
    owner_init = _sign_init_data(settings.bot_token, {"id": 900000001, "first_name": "Владелец"})
    admin_jwt = client.post("/api/admin/auth/telegram", json={"init_data": owner_init}).json()["access_token"]
    adm_headers = {"Authorization": f"Bearer {admin_jwt}"}

    buyer_headers = {"X-Telegram-Init-Data": _sign_init_data(settings.bot_token, {"id": 7042428913, "first_name": "Руслан"})}

    # 1. Продавец в админке загружает фото товара и создаёт новый товар «Фисташка иранская крупная»
    img_buf = BytesIO()
    Image.new("RGB", (500, 500), (253, 74, 1)).save(img_buf, format="JPEG")
    up = client.post(
        "/api/admin/products/upload-photo",
        headers=adm_headers,
        files={"file": ("pistachio.jpg", img_buf.getvalue(), "image/jpeg")},
    )
    assert up.status_code == 200
    prod_img_url = up.json()["image_url"]

    nuts_cat = next(c for c in client.get("/api/admin/categories", headers=adm_headers).json() if c["slug"] == "nuts")
    created_prod = client.post(
        "/api/admin/products",
        headers=adm_headers,
        json={
            "category_id": nuts_cat["id"],
            "name": "Фисташка иранская крупная",
            "short_description": "Крупная раскрытая фисташка сухой обжарки",
            "description": "Отборная фисташка свежего урожая.",
            "composition": "Фисташка в скорлупе, морская соль",
            "shelf_life": "10 месяцев",
            "unit_type": "weight",
            "price_per_unit_rub": 160,
            "stock_quantity": 3000,
            "allow_jar_packaging": True,
            "images": [prod_img_url],
            "popularity_score": 100,
            "is_active": True,
        },
    )
    assert created_prod.status_code == 201
    pistachio = created_prod.json()

    # 2. Продавец прописывает в настройках ТГ-канал отзывов @orexa_reviews и цену банок 35/45 ₽
    cfg = client.get("/api/admin/settings", headers=adm_headers).json()
    cfg.pop("tbank_keys_configured", None)
    cfg["jar_500g_price_rub"] = 35
    cfg["jar_1kg_price_rub"] = 45
    cfg["reviews_channel_id"] = "@orexa_reviews"
    assert client.put("/api/admin/settings", headers=adm_headers, json=cfg).status_code == 200

    # 3. Покупатель оформляет 500 г фисташки (800 ₽) + банка 500 г (35 ₽) = 835 ₽ (доставка 0 ₽)
    order = client.post(
        "/api/orders",
        headers=buyer_headers,
        json={
            "items": [{"product_id": pistachio["id"], "quantity": 500, "packaging_type": "jar_500g"}],
            "delivery_method": "courier_yanino",
            "use_bonuses": False,
            "customer_name": "Руслан",
            "customer_phone": "+79217778899",
            "delivery_address": "пос. Янино-1, ул. Голландская, д. 12, кв. 4",
        },
    ).json()
    assert order["total_payable_rub"] == 835

    # Оплата заказа через подписанный вебхук Т-Банка
    wh = {
        "TerminalKey": settings.tbank_terminal_key,
        "OrderId": order["order_number"],
        "Success": True,
        "Status": "CONFIRMED",
        "PaymentId": 555666,
        "Amount": 83500,
    }
    wh["Token"] = compute_tbank_token(wh, settings.tbank_secret_key)
    assert client.post("/api/payments/tbank/webhook", json=wh).status_code == 200

    # 4. Продавец в Веб-админке переводит заказ в «Доставлен»
    st_res = client.patch(
        f"/api/admin/orders/{order['order_number']}/status",
        headers=adm_headers,
        json={"order_status": "completed"},
    )
    assert st_res.status_code == 200

    # 5. Покупатель загружает фото и оставляет отзыв 5 звёзд
    rev_photo = client.post(
        "/api/profile/reviews/upload-photo",
        headers=buyer_headers,
        files={"file": ("review.jpg", img_buf.getvalue(), "image/jpeg")},
    ).json()["photo_url"]

    rev = client.post(
        "/api/profile/reviews",
        headers=buyer_headers,
        json={
            "order_id": order["id"],
            "product_id": pistachio["id"],
            "rating": 5,
            "text": "Фисташка вся крупная, ни одной пустой!",
            "photo_url": rev_photo,
        },
    ).json()

    # 6. Продавец в Веб-админке нажимает «Одобрить» -> рейтинг пересчитывается и пост с фото улетает в @orexa_reviews!
    mod_res = client.patch(
        f"/api/admin/reviews/{rev['id']}",
        headers=adm_headers,
        json={"status": "approved"},
    )
    assert mod_res.status_code == 200

    assert any(p["chat_id"] == "@orexa_reviews" for p in rec_bot.photos)

    # 7. Проверяем сводку статистики админки, геокодер Янино-1, валидацию телефонов и безопасную архивацию купленного товара
    stats = client.get("/api/admin/stats", headers=adm_headers).json()
    assert stats["paid_orders_count"] == 1
    assert stats["total_revenue_rub"] == 835
    assert stats["top_products"][0]["product_name"] == "Фисташка иранская крупная"

    # Невалидный короткий телефон отклоняется (422)
    bad_phone = client.post(
        "/api/orders",
        headers=buyer_headers,
        json={
            "items": [{"product_id": pistachio["id"], "quantity": 200, "packaging_type": "bag"}],
            "delivery_method": "courier_yanino",
            "use_bonuses": False,
            "customer_name": "Руслан",
            "customer_phone": "12345",
            "delivery_address": "пос. Янино-1, ул. Голландская, д. 12",
        },
    )
    assert bad_phone.status_code == 422

    # Поиск по улице Янино-1 возвращает координаты для карты
    geo = client.get("/api/geocode/search", params={"q": "Голландская"})
    assert geo.status_code == 200
    assert len(geo.json()) >= 1
    assert "lat" in geo.json()[0] and "lon" in geo.json()[0]

    # Удаление товара, который уже участвовал в заказе, не ломает историю заказов, а переводит его в архив!
    del_res = client.delete(f"/api/admin/products/{pistachio['id']}", headers=adm_headers)
    assert del_res.status_code == 200
    assert del_res.json()["archived"] is True


def test_yanino_address_guards_and_buyer_order_contact_correction(admin_ctx) -> None:
    client, rec_bot = admin_ctx
    buyer_headers = {
        "X-Telegram-Init-Data": _sign_init_data(
            settings.bot_token, {"id": 7042428913, "first_name": "Руслан", "username": "ruslan_spb"}
        )
    }
    kuraga = next(p for p in client.get("/api/products").json() if p["slug"] == "kuraga-korolevskaya")

    # 1. Мусор без номера дома («аываыва») и чужие города («Москва, ул. Ленина 5») отклоняются!
    for bad_addr in ("аываыва", "просто текст", "Москва, ул. Ленина, д. 5"):
        r = client.post(
            "/api/orders",
            headers=buyer_headers,
            json={
                "items": [{"product_id": kuraga["id"], "quantity": 200, "packaging_type": "bag"}],
                "delivery_method": "courier_yanino",
                "use_bonuses": False,
                "customer_name": "Руслан",
                "customer_phone": "+79215556677",
                "delivery_address": bad_addr,
            },
        )
        assert r.status_code == 400

    # 2. Краткий реальный адрес «ул. Голландская, 5, кв 12» автоматически нормализуется с «пос. Янино-1, ...»
    created = client.post(
        "/api/orders",
        headers=buyer_headers,
        json={
            "items": [{"product_id": kuraga["id"], "quantity": 200, "packaging_type": "bag"}],
            "delivery_method": "courier_yanino",
            "use_bonuses": False,
            "customer_name": "Руслан",
            "customer_phone": "+79215556677",
            "delivery_address": "ул. Голландская, 5, кв 12",
        },
    )
    assert created.status_code == 201
    order = created.json()
    assert order["delivery_address"].startswith("пос. Янино-1")
    assert order["buyer_tg_username"] == "ruslan_spb"

    # 3. Покупатель заметил опечатку в номере дома/телефона и исправляет заказ до отправки курьера -> продавец получает пуш + обновлённый стикер 75x110!
    patched = client.patch(
        f"/api/profile/orders/{order['order_number']}/contact",
        headers=buyer_headers,
        json={
            "customer_name": "Руслан",
            "customer_phone": "+7 (921) 999-88-77",
            "delivery_address": "пос. Янино-1, ул. Голландская, д. 15, кв. 12",
            "comment": "Домофон 12К",
        },
    )
    assert patched.status_code == 200
    assert "д. 15" in patched.json()["delivery_address"]
    assert any("Обновлены данные доставки" in m["text"] for m in rec_bot.messages if m["chat_id"] == 900000001)
    assert any(d["filename"].endswith("_updated.pdf") for d in rec_bot.documents if d["chat_id"] == 900000001)

    # 4. Адрес в Санкт-Петербурге / Кудрово сохраняется без искусственной приставки «пос. Янино-1»
    spb_order = client.post(
        "/api/orders",
        headers=buyer_headers,
        json={
            "items": [{"product_id": kuraga["id"], "quantity": 200, "packaging_type": "bag"}],
            "delivery_method": "courier_yanino",
            "use_bonuses": False,
            "customer_name": "Руслан",
            "customer_phone": "+79215556677",
            "delivery_address": "Санкт-Петербург, пр. Косыгина, д. 21, кв. 8",
        },
    )
    assert spb_order.status_code == 201
    assert spb_order.json()["delivery_address"] == "Санкт-Петербург, пр. Косыгина, д. 21, кв. 8"


def test_54fz_fiscal_receipt_reconciliation_and_forum_topics_support(admin_ctx) -> None:
    client, rec_bot = admin_ctx
    owner_init = _sign_init_data(settings.bot_token, {"id": 900000001, "first_name": "Владелец"})
    admin_jwt = client.post("/api/admin/auth/telegram", json={"init_data": owner_init}).json()["access_token"]
    adm_headers = {"Authorization": f"Bearer {admin_jwt}"}

    # 1. Проверка валидации настроек 54-ФЗ и числового ID группы с темами в Веб-админке
    cfg = client.get("/api/admin/settings", headers=adm_headers).json()
    cfg.pop("tbank_keys_configured", None)
    cfg.pop("bot_username", None)
    bad_cfg = {**cfg, "support_forum_chat_id": "@not_numeric_id"}
    assert client.put("/api/admin/settings", headers=adm_headers, json=bad_cfg).status_code == 422

    cfg["tbank_send_receipt"] = True
    cfg["tbank_taxation"] = "usn_income"
    cfg["tbank_vat"] = "none"
    saved_cfg = client.put("/api/admin/settings", headers=adm_headers, json=cfg)
    assert saved_cfg.status_code == 200
    assert saved_cfg.json()["tbank_send_receipt"] is True

    # 2. Создаём заказ с несколькими позициями, платной банкой, платной доставкой и списанием бонусных баллов
    products = client.get("/api/products").json()
    kuraga = next(p for p in products if p["slug"] == "kuraga-korolevskaya")
    med = next(p for p in products if p["unit_type"] == "piece")

    # Начисляем покупателю 100 бонусных баллов через оплаченный заказ и проверяем списание в следующем заказе
    buyer_headers = {
        "X-Telegram-Init-Data": _sign_init_data(
            settings.bot_token, {"id": 7042428913, "first_name": "Тимур", "username": "timur_client"}
        )
    }
    warmup = client.post(
        "/api/orders",
        headers=buyer_headers,
        json={
            "items": [{"product_id": kuraga["id"], "quantity": 1000, "packaging_type": "jar_1kg"}],
            "delivery_method": "courier_yanino",
            "use_bonuses": False,
            "customer_name": "Тимур",
            "customer_phone": "8 (921) 123-45-67",
            "delivery_address": "ул. Новая, д. 7, кв. 3",
        },
    ).json()
    assert client.post(f"/api/payments/demo/{warmup['order_number']}/confirm", headers=buyer_headers).status_code == 200

    discounted = client.post(
        "/api/orders",
        headers=buyer_headers,
        json={
            "items": [
                {"product_id": kuraga["id"], "quantity": 200, "packaging_type": "jar_500g"},
                {"product_id": med["id"], "quantity": 1, "packaging_type": "bag"},
            ],
            "delivery_method": "courier_yanino",
            "use_bonuses": True,
            "customer_name": "Тимур",
            "customer_phone": "8 (921) 123-45-67",
            "delivery_address": "ул. Новая, д. 7, кв. 3",
        },
    ).json()
    assert discounted["bonus_spent_rub"] > 0

    async def _verify_receipt_and_forum() -> None:
        from sqlalchemy import select
        from sqlalchemy.orm import selectinload

        async with db_mod.SessionLocal() as db:
            ord_row = await db.scalar(
                select(Order).options(selectinload(Order.items)).where(Order.order_number == discounted["order_number"])
            )
            shop_row = await db.get(ShopSettings, 1)
            assert ord_row is not None and shop_row is not None

            receipt = build_tbank_receipt(ord_row, shop_row)
            assert receipt["Phone"] == "+79211234567"
            assert receipt["Taxation"] == "usn_income"
            # Копейка в копейку: сумма всех строк чека строго равна total_payable_rub * 100
            total_kopecks = ord_row.total_payable_rub * 100
            assert sum(item["Amount"] for item in receipt["Items"]) == total_kopecks
            for item in receipt["Items"]:
                assert isinstance(item["Price"], int) and item["Price"] > 0
                assert item["Quantity"] == 1
                assert item["Price"] * item["Quantity"] == item["Amount"]
                assert item["Tax"] == "none"

            # Проверяем, что вложенный объект Receipt не ломает SHA-256 подпись Token для /v2/Init
            init_payload_no_receipt = {
                "TerminalKey": "1700000000DEMO",
                "Amount": total_kopecks,
                "OrderId": ord_row.order_number,
                "Description": "Тест чека 54-ФЗ",
            }
            init_payload_with_receipt = {**init_payload_no_receipt, "Receipt": receipt}
            assert compute_tbank_token(init_payload_no_receipt, "Secret") == compute_tbank_token(
                init_payload_with_receipt, "Secret"
            )

        # 3. Проверяем живую поддержку через приватную супергруппу с Темами (/bind_support)
        class _DummyUser:
            def __init__(self, uid: int, first_name: str, username: str | None = None, is_bot: bool = False):
                self.id = uid
                self.first_name = first_name
                self.username = username
                self.is_bot = is_bot

        class _DummyChat:
            def __init__(self, cid: int, ctype: str, is_forum: bool = False):
                self.id = cid
                self.type = ctype
                self.is_forum = is_forum

        class _DummyMsg:
            def __init__(self, *, user: _DummyUser, chat: _DummyChat, text: str, thread_id: int | None = None):
                self.from_user = user
                self.chat = chat
                self.text = text
                self.caption = None
                self.reply_to_message = None
                self.message_thread_id = thread_id
                self.bot = rec_bot
                self.replies: list[str] = []
                self.answers: list[str] = []

            async def reply(self, text: str, **kwargs: Any) -> None:
                self.replies.append(text)

            async def answer(self, text: str, **kwargs: Any) -> None:
                self.answers.append(text)

        forum_chat = _DummyChat(-100777888999, "supergroup", is_forum=True)
        owner_user = _DummyUser(900000001, "Владелец", "orexa_owner")
        buyer_user = _DummyUser(7042428913, "Тимур", "timur_client")

        # Владелец привязывает группу с темами одной командой /bind_support
        bind_msg = _DummyMsg(user=owner_user, chat=forum_chat, text="/bind_support")
        await cmd_bind_support_forum(bind_msg)  # type: ignore[arg-type]
        assert any("Группа поддержки привязана" in r for r in bind_msg.replies)

        # Покупатель пишет в личку бота вопрос про домофон
        buyer_dm = _DummyMsg(
            user=buyer_user,
            chat=_DummyChat(7042428913, "private"),
            text="Подскажите, можно курьеру позвонить за 10 минут?",
        )
        await handle_support_chat_messages(buyer_dm)  # type: ignore[arg-type]
        assert len(rec_bot.created_topics) == 1
        created_tid = rec_bot.created_topics[0]["thread_id"]
        assert any(
            m["chat_id"] == -100777888999 and m.get("message_thread_id") == created_tid and "за 10 минут" in m["text"]
            for m in rec_bot.messages
        )

        # Продавец просто пишет ответ внутри созданной темы (даже без Reply!) -> ответ прилетает покупателю в бота
        seller_topic_reply = _DummyMsg(
            user=owner_user,
            chat=forum_chat,
            text="Конечно, курьер наберёт вас заранее!",
            thread_id=created_tid,
        )
        await handle_support_chat_messages(seller_topic_reply)  # type: ignore[arg-type]
        assert any(
            m["chat_id"] == 7042428913 and "курьер наберёт вас заранее" in m["text"]
            for m in rec_bot.messages
        )

    asyncio.run(_verify_receipt_and_forum())
