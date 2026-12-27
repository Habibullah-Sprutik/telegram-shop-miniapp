import hashlib
import hmac
import json
import time
from urllib.parse import urlencode

from fastapi.testclient import TestClient
import pytest

from app.config import settings
from app.database import Base, create_db_engine, get_db
from app.main import app
from app.seed import seed_initial_data
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker


def _build_signed_init_data(bot_token: str, user_dict: dict, auth_date: int | None = None) -> str:
    ts = auth_date if auth_date is not None else int(time.time())
    params = {
        "auth_date": str(ts),
        "query_id": "AAHdF6IQAAAAAN0XohDhrOrc",
        "user": json.dumps(user_dict, separators=(",", ":"), ensure_ascii=False),
    }
    data_check_string = "\n".join(f"{k}={v}" for k, v in sorted(params.items()))
    secret_key = hmac.new(b"WebAppData", bot_token.encode("utf-8"), hashlib.sha256).digest()
    sig = hmac.new(secret_key, data_check_string.encode("utf-8"), hashlib.sha256).hexdigest()
    params["hash"] = sig
    return urlencode(params)


@pytest.fixture()
def client(tmp_path, monkeypatch):
    test_db_path = tmp_path / "test_orexa.db"
    test_engine = create_db_engine(f"sqlite+aiosqlite:///{test_db_path}")
    TestSession = async_sessionmaker(test_engine, expire_on_commit=False, class_=AsyncSession)

    monkeypatch.setattr(settings, "enable_bot_polling", False)
    monkeypatch.setattr(settings, "bot_token", "123456789:TEST_SECRET_BOT_TOKEN_FOR_HMAC")
    monkeypatch.setattr(settings, "admin_tg_ids", [777000111])
    monkeypatch.setattr(settings, "admin_login", "orexa_owner")
    monkeypatch.setattr(settings, "admin_password", "StrongTestPass!2026")
    monkeypatch.setattr(settings, "jwt_secret_key", "unit-test-jwt-secret-key-at-least-32-bytes")

    async def _init():
        async with test_engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with TestSession() as session:
            await seed_initial_data(session)

    import asyncio
    asyncio.run(_init())

    async def override_get_db():
        async with TestSession() as session:
            yield session

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as tc:
        yield tc
    app.dependency_overrides.clear()
    asyncio.run(test_engine.dispose())


def test_health_and_five_categories(client: TestClient) -> None:
    health = client.get("/api/health")
    assert health.status_code == 200
    assert health.json()["status"] == "ok"

    res = client.get("/api/categories")
    assert res.status_code == 200
    categories = res.json()
    assert [c["name"] for c in categories] == [
        "Сухофрукты",
        "Орехи",
        "Цукаты",
        "Специи и приправы",
        "Мёд, семена, чай",
    ]


def test_catalog_integer_prices_and_out_of_stock_at_end(client: TestClient) -> None:
    res = client.get("/api/products", params={"category": "nuts"})
    assert res.status_code == 200
    items = res.json()
    assert len(items) == 3

    # Кешью с остатком 0 обязан быть в самом конце списка
    assert items[-1]["slug"] == "keshyu-syroj-w320"
    assert items[-1]["in_stock"] is False
    assert items[-1]["stock_quantity"] == 0

    # Проверка целочисленных цен (никаких float)
    for item in items:
        assert isinstance(item["price_per_unit_rub"], int)
        assert isinstance(item["price_per_kg_rub"], int)
        assert item["price_per_kg_rub"] == item["price_per_unit_rub"] * 10

    # Фильтр in_stock_only скрывает нулевой остаток
    only_stock = client.get("/api/products", params={"category": "nuts", "in_stock_only": "true"}).json()
    assert len(only_stock) == 2
    assert all(p["in_stock"] is True for p in only_stock)


def test_cyrillic_case_and_yo_search_and_sorting(client: TestClient) -> None:
    # Запрос через «е» находит «Мёд» в любом регистре
    res_med = client.get("/api/products", params={"q": "МЕД ГОРНЫЙ"})
    assert res_med.status_code == 200
    found = res_med.json()
    assert len(found) == 1
    assert found[0]["slug"] == "med-gornyj-raznotrave-350g"
    assert found[0]["unit_type"] == "piece"
    assert found[0]["price_per_kg_rub"] is None

    # Несмежные слова («финики маджул» -> «Финики королевские Маджул») тоже находятся
    res_finiki = client.get("/api/products", params={"q": "финики маджул"})
    assert len(res_finiki.json()) == 1
    assert res_finiki.json()[0]["slug"] == "finiki-korolevskie-medjool"

    # Строчный запрос находит «Миндаль» с заглавной буквы
    res_mindal = client.get("/api/products", params={"q": "миндаль"})
    assert len(res_mindal.json()) == 1
    assert res_mindal.json()[0]["slug"] == "mindal-zharenyj"

    # Сортировка по возрастанию цены среди товаров в наличии
    sorted_asc = client.get("/api/products", params={"in_stock_only": "true", "sort": "price_asc"}).json()
    prices = [p["price_per_unit_rub"] for p in sorted_asc]
    assert prices == sorted(prices)


def test_product_detail_and_public_settings(client: TestClient) -> None:
    detail = client.get("/api/products/kuraga-korolevskaya")
    assert detail.status_code == 200
    body = detail.json()
    assert body["composition"] != ""
    assert body["shelf_life"] != ""
    assert body["reviews"] == []

    not_found = client.get("/api/products/non-existent-slug")
    assert not_found.status_code == 404

    pub = client.get("/api/settings/public")
    assert pub.status_code == 200
    cfg = pub.json()
    assert cfg["yanino_free_delivery_from_rub"] == 700
    assert cfg["jar_1kg_price_rub"] - cfg["jar_500g_price_rub"] == 10
    assert cfg["ozon_url"] == "https://ozon.ru/s/orexa"
    assert "payment_mode" not in cfg


def test_telegram_hmac_and_admin_jwt_security(client: TestClient) -> None:
    # Неверный пароль отклонён
    bad_login = client.post("/api/admin/auth/login", json={"login": "orexa_owner", "password": "wrong"})
    assert bad_login.status_code == 401

    # Верный пароль выдаёт рабочий JWT
    ok_login = client.post("/api/admin/auth/login", json={"login": "orexa_owner", "password": "StrongTestPass!2026"})
    assert ok_login.status_code == 200
    token = ok_login.json()["access_token"]

    me = client.get("/api/admin/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert me.status_code == 200
    assert me.json()["role"] == "admin"

    # Обычный покупатель с валидной подписью Telegram НЕ может войти в админку (403)
    buyer_init = _build_signed_init_data(settings.bot_token, {"id": 999888777, "first_name": "Покупатель"})
    buyer_attempt = client.post("/api/admin/auth/telegram", json={"init_data": buyer_init})
    assert buyer_attempt.status_code == 403

    # Подделанная подпись с ID владельца отклоняется на этапе HMAC (401)
    forged_init = buyer_init.replace("999888777", "777000111")
    forged_attempt = client.post("/api/admin/auth/telegram", json={"init_data": forged_init})
    assert forged_attempt.status_code == 401

    # Настоящий владелец с криптографически верной подписью входит успешно (200)
    owner_init = _build_signed_init_data(settings.bot_token, {"id": 777000111, "first_name": "Владелец"})
    owner_login = client.post("/api/admin/auth/telegram", json={"init_data": owner_init})
    assert owner_login.status_code == 200
    assert "access_token" in owner_login.json()
