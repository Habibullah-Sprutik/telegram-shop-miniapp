"""
Тесты по итогам независимого аудита (ветка audit-fixes).
Каждый тест воспроизводит найденную проблему: до исправления он падал.
"""
import asyncio
from datetime import datetime
from io import BytesIO
from typing import Any

from PIL import Image
import pytest
from sqlalchemy import func, select, update

from app.bot.handlers import cmd_bind_support_forum, handle_support_chat_messages
from app.config import Settings, settings
import app.database as db_mod
from app.models import BonusLedger, Order, Product, ShopSettings, User
from app.services.order_service import cancel_order, expire_stale_unpaid_orders, mark_order_paid
from app.services.tbank import compute_tbank_token
from tests.test_admin_and_2fa_security import RecordingBot, _sign_init_data, admin_ctx  # noqa: F401

BUYER_A = 7042428913
BUYER_B = 7042428999
OWNER = 900000001


def _headers(tg_id: int, name: str = "Покупатель") -> dict[str, str]:
    return {"X-Telegram-Init-Data": _sign_init_data(settings.bot_token, {"id": tg_id, "first_name": name})}


def _kuraga(client) -> dict[str, Any]:
    return next(p for p in client.get("/api/products").json() if p["slug"] == "kuraga-korolevskaya")


def _make_order(client, tg_id: int, qty: int = 200) -> dict[str, Any]:
    resp = client.post(
        "/api/orders",
        headers=_headers(tg_id),
        json={
            "items": [{"product_id": _kuraga(client)["id"], "quantity": qty, "packaging_type": "bag"}],
            "delivery_method": "courier_yanino",
            "use_bonuses": False,
            "customer_name": "Тест Тестов",
            "customer_phone": "+79215556677",
            "delivery_address": "пос. Янино-1, ул. Новая, д. 7, кв. 3",
        },
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


def _stock(client) -> int:
    return int(_kuraga(client)["stock_quantity"])


def _webhook(client, order: dict[str, Any], status: str = "CONFIRMED", amount_kopecks: int | None = None) -> None:
    body = {
        "TerminalKey": settings.tbank_terminal_key,
        "OrderId": order["order_number"],
        "Success": True,
        "Status": status,
        "PaymentId": 777,
        "Amount": order["total_payable_rub"] * 100 if amount_kopecks is None else amount_kopecks,
    }
    body["Token"] = compute_tbank_token(body, settings.tbank_secret_key)
    assert client.post("/api/payments/tbank/webhook", json=body).status_code == 200


# --- Безопасность ---


def test_admin_login_with_cyrillic_does_not_crash(admin_ctx) -> None:
    client, _ = admin_ctx
    resp = client.post("/api/admin/auth/login", json={"login": "админ", "password": "пароль-ёё"})
    assert resp.status_code == 401


def test_review_photo_path_traversal_is_rejected(admin_ctx) -> None:
    client, _ = admin_ctx
    order = _make_order(client, BUYER_A)
    assert client.post(f"/api/payments/demo/{order['order_number']}/confirm", headers=_headers(BUYER_A)).status_code == 200

    owner = _sign_init_data(settings.bot_token, {"id": OWNER, "first_name": "Владелец"})
    jwt_token = client.post("/api/admin/auth/telegram", json={"init_data": owner}).json()["access_token"]
    assert (
        client.patch(
            f"/api/admin/orders/{order['order_number']}/status",
            headers={"Authorization": f"Bearer {jwt_token}"},
            json={"order_status": "completed"},
        ).status_code
        == 200
    )

    for evil in (
        "/uploads/reviews/../../.env",
        "/uploads/reviews/../products/x.jpg",
        "/uploads/reviews/abc.jpg",
        "/uploads/reviews/" + "a" * 32 + ".php",
    ):
        resp = client.post(
            "/api/profile/reviews",
            headers=_headers(BUYER_A),
            json={
                "order_id": order["id"],
                "product_id": _kuraga(client)["id"],
                "rating": 5,
                "text": "ок",
                "photo_url": evil,
            },
        )
        assert resp.status_code == 400, evil


def test_orders_are_not_readable_by_strangers_or_when_orphaned(admin_ctx) -> None:
    client, _ = admin_ctx
    order = _make_order(client, BUYER_A)
    number = order["order_number"]

    assert client.get(f"/api/orders/{number}", headers=_headers(BUYER_A)).status_code == 200
    assert client.get(f"/api/orders/{number}", headers=_headers(BUYER_B)).status_code == 403
    assert client.post(f"/api/payments/demo/{number}/confirm", headers=_headers(BUYER_B)).status_code == 403

    async def _orphan() -> None:
        async with db_mod.SessionLocal() as db:
            await db.execute(update(Order).where(Order.order_number == number).values(user_id=None))
            await db.commit()

    asyncio.run(_orphan())
    # Заказ без владельца раньше открывался любому и «оплачивался» чужим кликом
    assert client.get(f"/api/orders/{number}", headers=_headers(BUYER_B)).status_code == 403
    assert client.post(f"/api/payments/demo/{number}/confirm", headers=_headers(BUYER_B)).status_code == 403


def test_demo_payment_is_blocked_on_production_unless_explicitly_allowed(admin_ctx, monkeypatch) -> None:
    client, _ = admin_ctx
    order = _make_order(client, BUYER_A)

    monkeypatch.setattr(settings, "allow_demo_payments", None)  # поведение по умолчанию при APP_ENV=production
    resp = client.post(f"/api/payments/demo/{order['order_number']}/confirm", headers=_headers(BUYER_A))
    assert resp.status_code == 403

    monkeypatch.setattr(settings, "allow_demo_payments", True)
    assert client.post(f"/api/payments/demo/{order['order_number']}/confirm", headers=_headers(BUYER_A)).status_code == 200


def test_production_refuses_to_start_with_weak_secrets() -> None:
    weak = Settings(app_env="production", admin_password="orexa-local-dev-pass", jwt_secret_key="short")
    with pytest.raises(RuntimeError):
        weak.validate_production_settings()

    default_pass = Settings(app_env="production", admin_password="change-me-in-env", jwt_secret_key="x" * 40)
    with pytest.raises(RuntimeError):
        default_pass.validate_production_settings()

    strong = Settings(app_env="production", admin_password="N0t-A-Weak-Pass-2026", jwt_secret_key="k" * 48)
    strong.validate_production_settings()

    # В разработке проверка не мешает
    Settings(app_env="development", admin_password="change-me-in-env").validate_production_settings()


def test_odd_numeric_ids_do_not_crash_catalog(admin_ctx) -> None:
    client, _ = admin_ctx
    assert client.get("/api/products/²").status_code == 404
    assert client.get("/api/products/99999999999999999999999").status_code == 404
    assert client.get("/api/products", params={"category": "99999999999999999999999"}).json() == []
    assert client.get("/api/products", params={"category": "²"}).json() == []


def test_marketplace_urls_must_be_https(admin_ctx) -> None:
    client, _ = admin_ctx
    owner = _sign_init_data(settings.bot_token, {"id": OWNER, "first_name": "Владелец"})
    jwt_token = client.post("/api/admin/auth/telegram", json={"init_data": owner}).json()["access_token"]
    headers = {"Authorization": f"Bearer {jwt_token}"}
    cfg = client.get("/api/admin/settings", headers=headers).json()
    for k in ("tbank_keys_configured", "bot_username"):
        cfg.pop(k, None)
    cfg["ozon_url"] = "javascript:alert(1)"
    assert client.put("/api/admin/settings", headers=headers, json=cfg).status_code == 422


# --- Деньги, остатки, гонки ---


def test_double_cancel_returns_stock_and_bonuses_only_once(admin_ctx) -> None:
    client, _ = admin_ctx
    before = _stock(client)
    order = _make_order(client, BUYER_A, qty=300)
    assert _stock(client) == before - 300

    async def _double_cancel() -> None:
        async def _one() -> None:
            async with db_mod.SessionLocal() as db:
                await cancel_order(db, order["order_number"], notify=False)

        await asyncio.gather(_one(), _one(), _one())

    asyncio.run(_double_cancel())
    assert _stock(client) == before  # раньше при гонке остаток возвращался дважды и склад «рос» из воздуха

    resp = client.post(f"/api/profile/orders/{order['order_number']}/cancel", headers=_headers(BUYER_A))
    assert resp.status_code == 200
    assert _stock(client) == before


def test_double_payment_confirmation_credits_cashback_once(admin_ctx) -> None:
    client, _ = admin_ctx
    order = _make_order(client, BUYER_A, qty=1000)

    async def _double_pay() -> None:
        async def _one() -> None:
            async with db_mod.SessionLocal() as db:
                await mark_order_paid(db, order["order_number"])

        await asyncio.gather(_one(), _one(), _one())

        async with db_mod.SessionLocal() as db:
            cashback_rows = (
                await db.scalar(
                    select(func.count(BonusLedger.id)).where(
                        BonusLedger.order_id == order["id"], BonusLedger.reason.like("Кэшбэк%")
                    )
                )
            ) or 0
            buyer = await db.scalar(select(User).where(User.tg_id == BUYER_A))
            assert cashback_rows == 1
            assert buyer is not None and buyer.bonus_balance_rub == order["bonus_earned_rub"]
            assert buyer.charity_total_rub == order["charity_amount_rub"]

    asyncio.run(_double_pay())


def test_payment_for_cancelled_order_is_not_swallowed_and_owner_is_alerted(admin_ctx) -> None:
    client, rec_bot = admin_ctx
    owner = _sign_init_data(settings.bot_token, {"id": OWNER, "first_name": "Владелец"})
    jwt_token = client.post("/api/admin/auth/telegram", json={"init_data": owner}).json()["access_token"]
    headers = {"Authorization": f"Bearer {jwt_token}"}

    before = _stock(client)
    order = _make_order(client, BUYER_A, qty=200)
    assert client.post(f"/api/profile/orders/{order['order_number']}/cancel", headers=_headers(BUYER_A)).status_code == 200
    assert _stock(client) == before

    rec_bot.messages.clear()
    _webhook(client, order)  # покупатель всё же оплатил по старой ссылке

    detail = client.get("/api/admin/orders", headers=headers, params={"q": order["order_number"]}).json()[0]
    assert detail["order_status"] == "cancelled"
    assert detail["payment_status"] == "cancelled"  # заказ не «воскрес» и склад второй раз не списан
    assert _stock(client) == before
    assert any(
        m["chat_id"] == OWNER and "не принята автоматически" in m["text"] and order["order_number"] in m["text"]
        for m in rec_bot.messages
    )


def test_webhook_with_wrong_amount_does_not_mark_order_paid(admin_ctx) -> None:
    client, rec_bot = admin_ctx
    order = _make_order(client, BUYER_A, qty=200)
    rec_bot.messages.clear()
    _webhook(client, order, amount_kopecks=100)  # 1 ₽ вместо полной суммы

    got = client.get(f"/api/orders/{order['order_number']}", headers=_headers(BUYER_A)).json()
    assert got["payment_status"] == "pending"
    assert any(m["chat_id"] == OWNER and "не принята автоматически" in m["text"] for m in rec_bot.messages)

    _webhook(client, order)  # корректная сумма проходит
    got = client.get(f"/api/orders/{order['order_number']}", headers=_headers(BUYER_A)).json()
    assert got["payment_status"] == "paid"


def test_notification_failure_does_not_break_payment(admin_ctx, monkeypatch) -> None:
    client, rec_bot = admin_ctx

    async def _boom(*_a: Any, **_k: Any) -> None:
        raise RuntimeError("telegram упал")

    monkeypatch.setattr(rec_bot, "send_message", _boom)
    order = _make_order(client, BUYER_A)
    resp = client.post(f"/api/payments/demo/{order['order_number']}/confirm", headers=_headers(BUYER_A))
    assert resp.status_code == 200
    assert resp.json()["payment_status"] == "paid"


def test_unpaid_orders_limit_and_automatic_expiry(admin_ctx, monkeypatch) -> None:
    client, _ = admin_ctx
    monkeypatch.setattr(settings, "max_open_unpaid_orders", 2)
    before = _stock(client)
    _make_order(client, BUYER_A, qty=100)
    _make_order(client, BUYER_A, qty=100)
    third = client.post(
        "/api/orders",
        headers=_headers(BUYER_A),
        json={
            "items": [{"product_id": _kuraga(client)["id"], "quantity": 100, "packaging_type": "bag"}],
            "delivery_method": "courier_yanino",
            "use_bonuses": False,
            "customer_name": "Тест",
            "customer_phone": "+79215556677",
            "delivery_address": "пос. Янино-1, ул. Новая, д. 7",
        },
    )
    assert third.status_code == 400
    assert _stock(client) == before - 200

    monkeypatch.setattr(settings, "unpaid_order_ttl_minutes", 0)

    async def _expire() -> int:
        async with db_mod.SessionLocal() as db:
            return await expire_stale_unpaid_orders(db)

    assert asyncio.run(_expire()) == 2
    assert _stock(client) == before  # «висящие» заказы больше не держат товар


def test_blank_customer_name_is_rejected(admin_ctx) -> None:
    client, _ = admin_ctx
    resp = client.post(
        "/api/orders",
        headers=_headers(BUYER_A),
        json={
            "items": [{"product_id": _kuraga(client)["id"], "quantity": 100, "packaging_type": "bag"}],
            "delivery_method": "courier_yanino",
            "use_bonuses": False,
            "customer_name": "   ",
            "customer_phone": "+79215556677",
            "delivery_address": "пос. Янино-1, ул. Новая, д. 7",
        },
    )
    assert resp.status_code == 422


def test_datetimes_are_serialized_with_utc_marker(admin_ctx) -> None:
    client, _ = admin_ctx
    order = _make_order(client, BUYER_A)
    created = order["created_at"]
    assert created.endswith("Z") or created.endswith("+00:00")
    assert datetime.fromisoformat(created.replace("Z", "+00:00")).tzinfo is not None


def test_first_open_parallel_requests_do_not_crash_on_user_creation(admin_ctx) -> None:
    from app.services.order_service import get_or_register_tg_user

    async def _race() -> None:
        async def _one() -> int:
            async with db_mod.SessionLocal() as db:
                user, _ = await get_or_register_tg_user(db, tg_id=5551234567, first_name="Гонка")
                return user.id

        ids = await asyncio.gather(*(_one() for _ in range(6)))
        assert len(set(ids)) == 1

    asyncio.run(_race())


# --- Бот и группа поддержки ---


class _Chat:
    def __init__(self, cid: int, ctype: str, is_forum: bool = False) -> None:
        self.id = cid
        self.type = ctype
        self.is_forum = is_forum


class _User:
    def __init__(self, uid: int, first_name: str = "Имя", is_bot: bool = False) -> None:
        self.id = uid
        self.first_name = first_name
        self.username = None
        self.is_bot = is_bot


class _Admin:
    def __init__(self, uid: int) -> None:
        self.user = _User(uid)


class _Msg:
    def __init__(self, bot: Any, chat: _Chat, text: str, user: _User | None, sender_chat: _Chat | None = None, thread_id: int | None = None) -> None:
        self.bot = bot
        self.chat = chat
        self.text = text
        self.caption = None
        self.from_user = user
        self.sender_chat = sender_chat
        self.message_thread_id = thread_id
        self.reply_to_message = None
        self.replies: list[str] = []
        self.answers: list[str] = []

    async def reply(self, text: str, **_k: Any) -> None:
        self.replies.append(text)

    async def answer(self, text: str, **_k: Any) -> None:
        self.answers.append(text)


def test_stranger_anonymous_admin_cannot_hijack_support_group(admin_ctx) -> None:
    _, rec_bot = admin_ctx

    async def _scenario() -> None:
        foreign_group = _Chat(-100999000111, "supergroup", is_forum=True)
        anon = _User(1087968824, "Group", is_bot=True)

        async def _admins_without_owner(_chat_id: int) -> list[_Admin]:
            return [_Admin(111), _Admin(222)]

        rec_bot.get_chat_administrators = _admins_without_owner  # type: ignore[attr-defined]
        msg = _Msg(rec_bot, foreign_group, "/bind_support", anon, sender_chat=foreign_group)
        await cmd_bind_support_forum(msg)  # type: ignore[arg-type]
        assert msg.replies == []

        async with db_mod.SessionLocal() as db:
            cfg = await db.get(ShopSettings, 1)
            assert cfg is not None and cfg.support_forum_chat_id != str(foreign_group.id)

        async def _admins_with_owner(_chat_id: int) -> list[_Admin]:
            return [_Admin(111), _Admin(OWNER)]

        rec_bot.get_chat_administrators = _admins_with_owner  # type: ignore[attr-defined]
        ok_msg = _Msg(rec_bot, foreign_group, "/bind_support", anon, sender_chat=foreign_group)
        await cmd_bind_support_forum(ok_msg)  # type: ignore[arg-type]
        assert any("привязана" in r for r in ok_msg.replies)

    asyncio.run(_scenario())


def test_rapid_buyer_messages_create_single_support_topic(admin_ctx, monkeypatch) -> None:
    _, rec_bot = admin_ctx
    orig_create = rec_bot.create_forum_topic

    async def _slow_create(*a: Any, **k: Any) -> Any:
        await asyncio.sleep(0.05)  # даём второму сообщению шанс проскочить раньше записи темы в базу
        return await orig_create(*a, **k)

    monkeypatch.setattr(rec_bot, "create_forum_topic", _slow_create)

    async def _scenario() -> None:
        forum = _Chat(-100123456789, "supergroup", is_forum=True)
        async with db_mod.SessionLocal() as db:
            cfg = await db.get(ShopSettings, 1)
            assert cfg is not None
            cfg.support_forum_chat_id = str(forum.id)
            await db.commit()

        buyer = _User(BUYER_A, "Тимур")
        dm = _Chat(BUYER_A, "private")
        msgs = [_Msg(rec_bot, dm, f"сообщение {i}", buyer) for i in range(3)]
        await asyncio.gather(*(handle_support_chat_messages(m) for m in msgs))  # type: ignore[arg-type]

    asyncio.run(_scenario())
    assert len(rec_bot.created_topics) == 1  # раньше создавалось по теме на каждое сообщение, ответы продавца терялись


def test_label_pdf_uses_moscow_time_and_marks_clipped_address(admin_ctx) -> None:
    from app.services.label_pdf import _clip_lines, generate_order_label_pdf

    assert _clip_lines(["a", "b", "c", "d"], 3) == ["a", "b", "…"]
    assert _clip_lines(["a"], 3) == ["a"]

    client, _ = admin_ctx
    order = _make_order(client, BUYER_A)

    async def _render() -> bytes:
        from sqlalchemy.orm import selectinload

        async with db_mod.SessionLocal() as db:
            row = await db.scalar(
                select(Order).options(selectinload(Order.items)).where(Order.order_number == order["order_number"])
            )
            assert row is not None and row.created_at.tzinfo is not None
            return generate_order_label_pdf(row)

    assert asyncio.run(_render()).startswith(b"%PDF")


def test_uploaded_oversized_image_is_rejected(admin_ctx) -> None:
    client, _ = admin_ctx
    owner = _sign_init_data(settings.bot_token, {"id": OWNER, "first_name": "Владелец"})
    jwt_token = client.post("/api/admin/auth/telegram", json={"init_data": owner}).json()["access_token"]

    big = BytesIO()
    Image.new("L", (7000, 7000), 128).save(big, format="PNG", optimize=True)  # ~49 Мпикс при малом весе файла
    assert len(big.getvalue()) < 8 * 1024 * 1024
    resp = client.post(
        "/api/admin/products/upload-photo",
        headers={"Authorization": f"Bearer {jwt_token}"},
        files={"file": ("big.png", big.getvalue(), "image/png")},
    )
    assert resp.status_code == 400


def test_paid_order_cancellation_triggers_tbank_refund_and_alerts_owner(admin_ctx, monkeypatch) -> None:
    import app.services.order_service as os_mod

    client, rec_bot = admin_ctx
    order = _make_order(client, BUYER_A, qty=200)
    assert client.post(f"/api/payments/demo/{order['order_number']}/confirm", headers=_headers(BUYER_A)).status_code == 200

    called_refunds: list[dict[str, Any]] = []

    async def _fake_cancel_tbank(*, payment_id: str, receipt: dict[str, Any] | None = None, **_kw: Any) -> dict[str, Any]:
        called_refunds.append({"payment_id": payment_id, "receipt": receipt})
        return {"status": "REFUNDED"}

    monkeypatch.setattr(os_mod, "cancel_tbank_payment", _fake_cancel_tbank)

    async def _prep_and_cancel() -> None:
        async with db_mod.SessionLocal() as db:
            cfg = await db.get(ShopSettings, 1)
            assert cfg is not None
            cfg.payment_mode = "tbank_test"
            cfg.tbank_send_receipt = True
            await db.execute(
                update(Order).where(Order.order_number == order["order_number"]).values(tbank_payment_id="900500")
            )
            await db.commit()

        rec_bot.messages.clear()
        async with db_mod.SessionLocal() as db:
            await cancel_order(db, order["order_number"], notify=True)

    asyncio.run(_prep_and_cancel())
    assert len(called_refunds) == 1
    assert called_refunds[0]["payment_id"] == "900500"
    assert called_refunds[0]["receipt"] is not None
    assert any(m["chat_id"] == OWNER and "Автовозврат средств" in m["text"] for m in rec_bot.messages)


def test_support_forwards_photos_both_ways(admin_ctx) -> None:
    _, rec_bot = admin_ctx

    class _FakePhoto:
        def __init__(self, fid: str) -> None:
            self.file_id = fid

    async def _scenario() -> None:
        forum = _Chat(-100555666777, "supergroup", is_forum=True)
        async with db_mod.SessionLocal() as db:
            cfg = await db.get(ShopSettings, 1)
            assert cfg is not None
            cfg.support_forum_chat_id = str(forum.id)
            await db.commit()

        buyer = _User(BUYER_A, "Тимур")
        dm = _Chat(BUYER_A, "private")
        photo_msg = _Msg(rec_bot, dm, "", buyer)
        photo_msg.caption = "Треснула крышка банки"  # type: ignore[assignment]
        photo_msg.photo = [_FakePhoto("file_id_buyer_photo")]  # type: ignore[attr-defined]

        await handle_support_chat_messages(photo_msg)  # type: ignore[arg-type]
        assert len(rec_bot.created_topics) == 1
        tid = rec_bot.created_topics[0]["thread_id"]
        assert any(p["chat_id"] == forum.id and "Треснула крышка" in p["caption"] for p in rec_bot.photos)

        seller = _User(OWNER, "Владелец")
        seller_photo_msg = _Msg(rec_bot, forum, "", seller, thread_id=tid)
        seller_photo_msg.caption = "Выслали новую банку с курьером"  # type: ignore[assignment]
        seller_photo_msg.photo = [_FakePhoto("file_id_seller_photo")]  # type: ignore[attr-defined]

        await handle_support_chat_messages(seller_photo_msg)  # type: ignore[arg-type]
        assert any(p["chat_id"] == BUYER_A and "новую банку" in p["caption"] for p in rec_bot.photos)

    asyncio.run(_scenario())


def test_tbank_outage_gives_readable_error_and_keeps_stock(admin_ctx, monkeypatch) -> None:
    import httpx

    import app.services.order_service as os_mod

    client, _ = admin_ctx

    async def _down(**_kw: Any) -> dict[str, str]:
        raise httpx.ConnectTimeout("")

    monkeypatch.setattr(os_mod, "init_tbank_payment", _down)

    owner = _sign_init_data(settings.bot_token, {"id": OWNER, "first_name": "Владелец"})
    jwt_token = client.post("/api/admin/auth/telegram", json={"init_data": owner}).json()["access_token"]
    headers = {"Authorization": f"Bearer {jwt_token}"}
    cfg = client.get("/api/admin/settings", headers=headers).json()
    for k in ("tbank_keys_configured", "bot_username"):
        cfg.pop(k, None)
    cfg["payment_mode"] = "tbank_test"
    assert client.put("/api/admin/settings", headers=headers, json=cfg).status_code == 200

    before = _stock(client)
    resp = client.post(
        "/api/orders",
        headers=_headers(BUYER_A),
        json={
            "items": [{"product_id": _kuraga(client)["id"], "quantity": 300, "packaging_type": "bag"}],
            "delivery_method": "courier_yanino",
            "use_bonuses": False,
            "customer_name": "Тест",
            "customer_phone": "+79215556677",
            "delivery_address": "пос. Янино-1, ул. Новая, д. 7",
        },
    )
    assert resp.status_code == 502
    assert "недоступен" in resp.json()["detail"]
    assert _stock(client) == before  # заказ не создан, товар не «завис» на складе


def test_legal_requisites_validation(admin_ctx) -> None:
    client, _ = admin_ctx
    owner = _sign_init_data(settings.bot_token, {"id": OWNER, "first_name": "Владелец"})
    jwt_token = client.post("/api/admin/auth/telegram", json={"init_data": owner}).json()["access_token"]
    headers = {"Authorization": f"Bearer {jwt_token}"}

    cfg = client.get("/api/admin/settings", headers=headers).json()
    for k in ("tbank_keys_configured", "bot_username"):
        cfg.pop(k, None)

    # Невалидный ИНН отклоняется (422)
    assert client.put("/api/admin/settings", headers=headers, json={**cfg, "seller_inn": "123"}).status_code == 422

    # Валидные реквизиты ИП сохраняются и отдаются на витрину
    cfg["seller_legal_name"] = "ИП Тестовый Предприниматель"
    cfg["seller_inn"] = "780112345678"
    cfg["seller_ogrnip"] = "324784700012345"
    assert client.put("/api/admin/settings", headers=headers, json=cfg).status_code == 200
    pub = client.get("/api/settings/public").json()
    assert pub["seller_legal_name"] == "ИП Тестовый Предприниматель"
    assert pub["seller_inn"] == "780112345678"


def test_admin_order_search_matches_unformatted_phone_digits(admin_ctx) -> None:
    client, _ = admin_ctx
    resp = client.post(
        "/api/orders",
        headers=_headers(BUYER_A),
        json={
            "items": [{"product_id": _kuraga(client)["id"], "quantity": 200, "packaging_type": "bag"}],
            "delivery_method": "courier_yanino",
            "use_bonuses": False,
            "customer_name": "Телефон Формат",
            "customer_phone": "+7 (921) 888-77-66",
            "delivery_address": "пос. Янино-1, ул. Новая, д. 7",
        },
    )
    assert resp.status_code == 201
    order_num = resp.json()["order_number"]

    owner = _sign_init_data(settings.bot_token, {"id": OWNER, "first_name": "Владелец"})
    jwt_token = client.post("/api/admin/auth/telegram", json={"init_data": owner}).json()["access_token"]
    headers = {"Authorization": f"Bearer {jwt_token}"}

    for query in ("9218887766", "89218887766", "+79218887766", "8887766"):
        found = client.get(f"/api/admin/orders?q={query}", headers=headers).json()
        assert any(o["order_number"] == order_num for o in found), f"Не найден по запросу {query}"


def test_review_verified_purchase_badge_and_opt_in_username(admin_ctx) -> None:
    from app.routers.admin import _resolve_channel_target

    assert _resolve_channel_target("5754358998") == -1005754358998
    assert _resolve_channel_target("-1005754358998") == -1005754358998
    assert _resolve_channel_target("@orexa_reviews") == "@orexa_reviews"

    client, _ = admin_ctx
    buyer_with_uname = _sign_init_data(
        settings.bot_token,
        {"id": 777000111, "first_name": "Ильяс", "username": "ilyas_real"},
    )
    h_buyer = {"X-Telegram-Init-Data": buyer_with_uname}
    prod_id = _kuraga(client)["id"]

    order = client.post(
        "/api/orders",
        headers=h_buyer,
        json={
            "items": [{"product_id": prod_id, "quantity": 500, "packaging_type": "bag"}],
            "delivery_method": "courier_yanino",
            "use_bonuses": False,
            "customer_name": "Ильяс",
            "customer_phone": "+79213334455",
            "delivery_address": "пос. Янино-1, ул. Новая, д. 7",
        },
    ).json()
    order_num = order["order_number"]
    assert client.post(f"/api/payments/demo/{order_num}/confirm", headers=h_buyer).status_code == 200

    owner = _sign_init_data(settings.bot_token, {"id": OWNER, "first_name": "Владелец"})
    jwt_token = client.post("/api/admin/auth/telegram", json={"init_data": owner}).json()["access_token"]
    h_admin = {"Authorization": f"Bearer {jwt_token}"}
    assert client.patch(f"/api/admin/orders/{order_num}/status", headers=h_admin, json={"order_status": "completed"}).status_code == 200

    rev = client.post(
        "/api/profile/reviews",
        headers=h_buyer,
        json={
            "order_id": order["id"],
            "product_id": prod_id,
            "rating": 5,
            "text": "Отличная курага!",
            "show_username": True,
        },
    )
    assert rev.status_code == 201
    rev_id = rev.json()["id"]
    assert client.patch(f"/api/admin/reviews/{rev_id}", headers=h_admin, json={"status": "approved"}).status_code == 200

    detail = client.get(f"/api/products/{prod_id}").json()
    matched = [r for r in detail["reviews"] if r["id"] == rev_id]
    assert len(matched) == 1
    assert matched[0]["author_username"] == "ilyas_real"
    assert matched[0]["order_number"] == order_num
    assert matched[0]["purchased_label"] == "500 г"


def test_admin_product_video_upload_and_extended_limits(admin_ctx) -> None:
    """Админ может загружать к товару короткие видеообзоры MP4/MOV/WEBM (с проверкой сигнатуры) и описания до 10 000 симв."""
    client, _ = admin_ctx
    owner = _sign_init_data(settings.bot_token, {"id": OWNER, "first_name": "Владелец"})
    jwt_token = client.post("/api/admin/auth/telegram", json={"init_data": owner}).json()["access_token"]
    h_admin = {"Authorization": f"Bearer {jwt_token}"}

    # Настоящая сигнатура контейнера MP4 (ISO BMFF ftyp)
    fake_valid_mp4 = b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom" + b"\x00" * 64
    up_ok = client.post(
        "/api/admin/products/upload-photo",
        headers=h_admin,
        files={"file": ("overview.mp4", fake_valid_mp4, "video/mp4")},
    )
    assert up_ok.status_code == 200
    video_url = up_ok.json()["image_url"]
    assert video_url.startswith("/uploads/products/") and video_url.endswith(".mp4")

    # Поддельный файл под видом .mp4 отклоняется
    up_bad = client.post(
        "/api/admin/products/upload-photo",
        headers=h_admin,
        files={"file": ("evil.mp4", b"<html>not a video</html>", "video/mp4")},
    )
    assert up_bad.status_code == 400

    # Товар с длинным заголовком (до 300 симв.), описанием (7000 симв.) и видео сохраняется
    cats = client.get("/api/admin/categories", headers=h_admin).json()
    long_desc = "Подробное описание манго. " * 250  # ~6500 символов
    created = client.post(
        "/api/admin/products",
        headers=h_admin,
        json={
            "category_id": cats[0]["id"],
            "name": "Манго сушёное натуральное без сахара Королевское крупный лист " * 4,
            "short_description": "Свежий урожай, мягкие ломтики без сиропа и консервантов",
            "description": long_desc,
            "composition": "100% спелое манго натуральной сушки",
            "shelf_life": "12 месяцев в сухом прохладном месте при температуре до +20 °C",
            "unit_type": "weight",
            "price_per_unit_rub": 160,
            "stock_quantity": 5000,
            "allow_jar_packaging": True,
            "images": [video_url],
            "popularity_score": 80,
            "is_active": True,
        },
    )
    assert created.status_code == 201
    assert video_url in created.json()["images"]
    # Чистим тестовый видеофайл с локального диска после теста
    from app.config import BACKEND_DIR

    (BACKEND_DIR / video_url.lstrip("/")).unlink(missing_ok=True)


def test_admin_2fa_telegram_yes_no_button_flow(admin_ctx, monkeypatch) -> None:
    """Проверка 1-клик подтверждения входа в Веб-админку из Telegram («Да, это я» / «Нет, заблокировать») с IP и устройством."""
    from app.routers import auth as auth_mod

    client, _ = admin_ctx
    auth_mod.clear_login_rate_limits()
    monkeypatch.setattr(settings, "admin_require_tg_2fa", True)

    # 1. Сценарий «Да, это я»: браузер логинится и сразу получает JWT через poll-2fa без ввода 6 цифр
    res1 = client.post(
        "/api/admin/auth/login",
        headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/131.0.0.0 Safari/537.36"},
        json={"login": settings.admin_login, "password": settings.admin_password},
    )
    assert res1.status_code == 200
    cid1 = res1.json()["challenge_id"]
    assert res1.json()["requires_2fa"] is True

    poll_wait = client.get(f"/api/admin/auth/poll-2fa?challenge_id={cid1}")
    assert poll_wait.status_code == 200 and poll_wait.json()["status"] == "pending"

    short_id_1 = auth_mod._PENDING_2FA[cid1]["short_id"]
    assert "Windows" in auth_mod._PENDING_2FA[cid1]["device"]
    assert "Chrome" in auth_mod._PENDING_2FA[cid1]["device"]

    outcome, _ = auth_mod.resolve_2fa_button_decision(short_id_1, approve=True, admin_tg_id=OWNER)
    assert outcome == "approved"

    poll_ok = client.get(f"/api/admin/auth/poll-2fa?challenge_id={cid1}")
    assert poll_ok.status_code == 200
    assert poll_ok.json()["status"] == "approved"
    assert len(poll_ok.json()["access_token"]) > 20

    # 2. Сценарий «Нет, заблокировать»: отклоняет вход и блокирует IP
    res2 = client.post(
        "/api/admin/auth/login",
        headers={"X-Forwarded-For": "203.0.113.77", "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X) Safari/605.1"},
        json={"login": settings.admin_login, "password": settings.admin_password},
    )
    cid2 = res2.json()["challenge_id"]
    short_id_2 = auth_mod._PENDING_2FA[cid2]["short_id"]
    outcome2, _ = auth_mod.resolve_2fa_button_decision(short_id_2, approve=False, admin_tg_id=OWNER)
    assert outcome2 == "rejected"

    poll_blocked = client.get(
        f"/api/admin/auth/poll-2fa?challenge_id={cid2}",
        headers={"X-Forwarded-For": "203.0.113.77"},
    )
    assert poll_blocked.status_code == 403
    auth_mod.clear_login_rate_limits()
