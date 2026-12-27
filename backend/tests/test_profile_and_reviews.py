import asyncio
import hashlib
import hmac
from io import BytesIO
import json
import time
from urllib.parse import urlencode

from fastapi.testclient import TestClient
from PIL import Image
import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import settings
import app.database as db_mod
from app.database import Base, create_db_engine, get_db
from app.main import app
from app.models import Product, Review
from app.seed import seed_initial_data
import app.services.image_upload as image_upload_mod
from app.services.order_service import mark_order_paid, update_order_status
from app.services.review_service import recalculate_product_rating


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
def profile_ctx(tmp_path, monkeypatch):
    test_db_path = tmp_path / "test_profile.db"
    test_engine = create_db_engine(f"sqlite+aiosqlite:///{test_db_path}")
    TestSession = async_sessionmaker(test_engine, expire_on_commit=False, class_=AsyncSession)

    monkeypatch.setattr(db_mod, "SessionLocal", TestSession)
    monkeypatch.setattr(image_upload_mod, "BACKEND_DIR", tmp_path)
    monkeypatch.setattr(settings, "app_env", "production")
    monkeypatch.setattr(settings, "allow_demo_payments", True)
    monkeypatch.setattr(settings, "admin_password", "AuditTestPass!2026")
    monkeypatch.setattr(settings, "jwt_secret_key", "audit-test-jwt-secret-key-0123456789abcdef")
    monkeypatch.setattr(settings, "enable_bot_polling", False)
    monkeypatch.setattr(settings, "bot_token", "123456:PROFILE_TEST_TOKEN")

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
        yield tc, TestSession

    app.dependency_overrides.clear()
    asyncio.run(test_engine.dispose())


def test_saved_addresses_and_repeat_order_with_stock_checks(profile_ctx) -> None:
    client, TestSession = profile_ctx
    buyer_headers = {"X-Telegram-Init-Data": _sign_init_data(settings.bot_token, {"id": 8001, "first_name": "Аслан"})}

    # Добавление и удаление адресов
    addr = client.post(
        "/api/profile/addresses",
        headers=buyer_headers,
        json={"address_line": "пос. Янино-1, ул. Ясная, д. 10, кв. 8", "comment": "Код 88"},
    )
    assert addr.status_code == 201
    addr_id = addr.json()["id"]

    products = client.get("/api/products").json()
    kuraga = next(p for p in products if p["slug"] == "kuraga-korolevskaya")
    finiki = next(p for p in products if p["slug"] == "finiki-korolevskie-medjool")

    order = client.post(
        "/api/orders",
        headers=buyer_headers,
        json={
            "items": [
                {"product_id": kuraga["id"], "quantity": 500, "packaging_type": "jar_500g"},
                {"product_id": finiki["id"], "quantity": 400, "packaging_type": "bag"},
            ],
            "delivery_method": "courier_yanino",
            "use_bonuses": False,
            "customer_name": "Аслан",
            "customer_phone": "+79991112233",
            "delivery_address": "пос. Янино-1, ул. Ясная, д. 10, кв. 8",
        },
    ).json()

    # Предположим, финики закончились (stock=0), а у кураги осталось только 300 г
    async def _mutate_stock():
        async with TestSession() as db:
            p_kuraga = await db.get(Product, kuraga["id"])
            p_finiki = await db.get(Product, finiki["id"])
            assert p_kuraga is not None and p_finiki is not None
            p_kuraga.stock_quantity = 300
            p_finiki.stock_quantity = 0
            await db.commit()

    asyncio.run(_mutate_stock())

    rep = client.post(f"/api/profile/orders/{order['order_number']}/repeat", headers=buyer_headers)
    assert rep.status_code == 200
    rep_body = rep.json()
    assert len(rep_body["added_items"]) == 1
    assert rep_body["added_items"][0]["quantity"] == 300  # урезано до актуального остатка 300 г
    assert rep_body["added_items"][0]["packaging_type"] == "jar_500g"
    assert "Финики королевские Маджул" in rep_body["unavailable_names"]

    assert client.delete(f"/api/profile/addresses/{addr_id}", headers=buyer_headers).status_code == 204


def test_review_permissions_image_validation_and_rating_recalc(profile_ctx) -> None:
    client, TestSession = profile_ctx
    buyer_headers = {"X-Telegram-Init-Data": _sign_init_data(settings.bot_token, {"id": 8002, "first_name": "Диана"})}
    other_headers = {"X-Telegram-Init-Data": _sign_init_data(settings.bot_token, {"id": 8003, "first_name": "Чужой"})}

    products = client.get("/api/products").json()
    kuraga = next(p for p in products if p["slug"] == "kuraga-korolevskaya")
    mindal = next(p for p in products if p["slug"] == "mindal-zharenyj")

    order = client.post(
        "/api/orders",
        headers=buyer_headers,
        json={
            "items": [{"product_id": kuraga["id"], "quantity": 300, "packaging_type": "bag"}],
            "delivery_method": "courier_yanino",
            "use_bonuses": False,
            "customer_name": "Диана",
            "customer_phone": "+79994445566",
            "delivery_address": "пос. Янино-1, ул. Новая, д. 3",
        },
    ).json()

    # 1. До оплаты и доставки оставить отзыв нельзя (400)
    early = client.post(
        "/api/profile/reviews",
        headers=buyer_headers,
        json={"order_id": order["id"], "product_id": kuraga["id"], "rating": 5, "text": "Супер"},
    )
    assert early.status_code == 400

    # Оплачиваем и завершаем доставку заказа
    async def _complete_order():
        async with TestSession() as db:
            await mark_order_paid(db, order["order_number"])
            await update_order_status(db, order["order_number"], "completed")

    asyncio.run(_complete_order())

    # 2. На не купленный в этом заказе товар (миндаль) отзыв запрещён (403)
    not_bought = client.post(
        "/api/profile/reviews",
        headers=buyer_headers,
        json={"order_id": order["id"], "product_id": mindal["id"], "rating": 5, "text": "Фейк"},
    )
    assert not_bought.status_code == 403

    # 3. Чужой пользователь не может оставить отзыв по чужому заказу (404)
    stranger = client.post(
        "/api/profile/reviews",
        headers=other_headers,
        json={"order_id": order["id"], "product_id": kuraga["id"], "rating": 1, "text": "Хейт"},
    )
    assert stranger.status_code == 404

    # 4. Загрузка вредоносного файла под видом картинки блокируется Pillow (400)
    fake_file = client.post(
        "/api/profile/reviews/upload-photo",
        headers=buyer_headers,
        files={"file": ("exploit.jpg", b"<?php echo 1; ?>", "image/jpeg")},
    )
    assert fake_file.status_code == 400

    # 5. Загрузка настоящего изображения проходит и пережимается в безопасный JPEG
    img_buf = BytesIO()
    Image.new("RGB", (400, 300), (253, 74, 1)).save(img_buf, format="PNG")
    img_buf.seek(0)
    ok_upload = client.post(
        "/api/profile/reviews/upload-photo",
        headers=buyer_headers,
        files={"file": ("photo.png", img_buf.getvalue(), "image/png")},
    )
    assert ok_upload.status_code == 200
    photo_url = ok_upload.json()["photo_url"]
    assert photo_url.startswith("/uploads/reviews/")

    # 6. Отправка легального отзыва проходит со статусом 'pending' (на модерации)
    ok_rev = client.post(
        "/api/profile/reviews",
        headers=buyer_headers,
        json={
            "order_id": order["id"],
            "product_id": kuraga["id"],
            "rating": 5,
            "text": "Очень мягкая и сладкая курага!",
            "photo_url": photo_url,
        },
    )
    assert ok_rev.status_code == 201
    rev_id = ok_rev.json()["id"]
    assert ok_rev.json()["status"] == "pending"

    # Повторный отзыв на тот же товар того же заказа блокируется (400)
    dup_rev = client.post(
        "/api/profile/reviews",
        headers=buyer_headers,
        json={"order_id": order["id"], "product_id": kuraga["id"], "rating": 4, "text": "Дубль"},
    )
    assert dup_rev.status_code == 400

    # Пока 'pending' — в публичной карточке товара отзыв ещё не виден; после одобрения модератором появляется и считает рейтинг 5.0 (50)
    assert len(client.get("/api/products/kuraga-korolevskaya").json()["reviews"]) == 0

    async def _approve_review():
        async with TestSession() as db:
            r = await db.get(Review, rev_id)
            assert r is not None
            r.status = "approved"
            await db.commit()
            await recalculate_product_rating(db, kuraga["id"])

    asyncio.run(_approve_review())

    detail_after = client.get("/api/products/kuraga-korolevskaya").json()
    assert detail_after["reviews_count"] == 1
    assert detail_after["rating_avg_x10"] == 50
    assert detail_after["reviews"][0]["text"] == "Очень мягкая и сладкая курага!"
