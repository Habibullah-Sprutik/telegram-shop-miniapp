import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
import logging
import time

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import select, text

from app.bot.runner import start_bot_polling_if_configured, stop_bot_polling
from app.config import BACKEND_DIR, PROJECT_ROOT, settings
import app.database as db_mod
from app.database import Base, SessionLocal, engine
from app.models import Review
from app.routers import admin, auth, catalog, geocode, max_webhook, orders, profile, settings as settings_router
from app.seed import seed_initial_data
from app.services.max_bot import ensure_max_webhook_registered
from app.services.order_service import expire_stale_unpaid_orders

logger = logging.getLogger(__name__)


async def _ensure_schema_columns() -> None:
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        if settings.database_url.startswith("sqlite"):
            cols = (await conn.execute(text("PRAGMA table_info(shop_settings)"))).fetchall()
            col_names = {str(r[1]) for r in cols}
            new_settings_cols = {
                "reviews_channel_id": "VARCHAR(120) NOT NULL DEFAULT ''",
                "support_tg_username": "VARCHAR(100) NOT NULL DEFAULT ''",
                "support_forum_chat_id": "VARCHAR(64) NOT NULL DEFAULT ''",
                "tbank_send_receipt": "BOOLEAN NOT NULL DEFAULT 0",
                "tbank_taxation": "VARCHAR(32) NOT NULL DEFAULT 'usn_income'",
                "tbank_vat": "VARCHAR(16) NOT NULL DEFAULT 'none'",
                "seller_legal_name": "VARCHAR(200) NOT NULL DEFAULT 'ИП Соколов Артём Андреевич'",
                "seller_inn": "VARCHAR(20) NOT NULL DEFAULT '781012345678'",
                "seller_ogrnip": "VARCHAR(24) NOT NULL DEFAULT '324784700012345'",
                "tg_channel_url": "VARCHAR(300) NOT NULL DEFAULT 'https://t.me/orexa_channel'",
                "max_channel_url": "VARCHAR(300) NOT NULL DEFAULT 'https://max.ru/join/orexa_channel'",
                "max_bot_url": "VARCHAR(300) NOT NULL DEFAULT 'https://max.ru/orexa_max_bot'",
            }
            for col_name, col_ddl in new_settings_cols.items():
                if col_name not in col_names:
                    await conn.execute(text(f"ALTER TABLE shop_settings ADD COLUMN {col_name} {col_ddl}"))

            user_cols = (await conn.execute(text("PRAGMA table_info(users)"))).fetchall()
            user_col_names = {str(r[1]) for r in user_cols}
            new_user_cols = {
                "support_topic_id": "INTEGER",
                "platform": "VARCHAR(16) NOT NULL DEFAULT 'telegram'",
                "max_user_id": "BIGINT",
                "saved_cart_json": "TEXT NOT NULL DEFAULT '[]'",
                "saved_cart_updated_at": "DATETIME",
                "last_seen_at": "DATETIME",
            }
            for u_col, u_ddl in new_user_cols.items():
                if u_col not in user_col_names:
                    await conn.execute(text(f"ALTER TABLE users ADD COLUMN {u_col} {u_ddl}"))
            await conn.execute(
                text("CREATE UNIQUE INDEX IF NOT EXISTS uq_users_max_user_id ON users (max_user_id)")
            )

            rev_cols = (await conn.execute(text("PRAGMA table_info(reviews)"))).fetchall()
            rev_col_names = {str(r[1]) for r in rev_cols}
            if "author_username" not in rev_col_names:
                await conn.execute(text("ALTER TABLE reviews ADD COLUMN author_username VARCHAR(80)"))
            if "author_platform" not in rev_col_names:
                await conn.execute(text("ALTER TABLE reviews ADD COLUMN author_platform VARCHAR(16) NOT NULL DEFAULT 'telegram'"))
            if "photos_json" not in rev_col_names:
                await conn.execute(text("ALTER TABLE reviews ADD COLUMN photos_json TEXT NOT NULL DEFAULT '[]'"))

            prod_cols = (await conn.execute(text("PRAGMA table_info(products)"))).fetchall()
            prod_col_names = {str(r[1]) for r in prod_cols}
            if "old_price_per_unit_rub" not in prod_col_names:
                await conn.execute(text("ALTER TABLE products ADD COLUMN old_price_per_unit_rub INTEGER"))

            ord_cols = (await conn.execute(text("PRAGMA table_info(orders)"))).fetchall()
            ord_col_names = {str(r[1]) for r in ord_cols}
            if "invoice_issued_at" not in ord_col_names:
                await conn.execute(text("ALTER TABLE orders ADD COLUMN invoice_issued_at DATETIME"))
            if "payment_url_created_at" not in ord_col_names:
                await conn.execute(text("ALTER TABLE orders ADD COLUMN payment_url_created_at DATETIME"))
            if "ozon_invoice_tg_msg_id" not in ord_col_names:
                await conn.execute(text("ALTER TABLE orders ADD COLUMN ozon_invoice_tg_msg_id INTEGER"))

            await conn.execute(
                text(
                    "CREATE UNIQUE INDEX IF NOT EXISTS uq_reviews_user_order_product "
                    "ON reviews (user_id, order_id, product_id)"
                )
            )


async def _cleanup_orphan_review_photos() -> None:
    """Удаляет с диска временные фото отзывов старше 2 часов, если покупатель закрыл окно и не отправил отзыв."""
    rev_dir = BACKEND_DIR / "uploads" / "reviews"
    if not rev_dir.is_dir():
        return
    cutoff_ts = time.time() - 7200
    old_files = [p for p in rev_dir.glob("*.jpg") if p.is_file() and p.stat().st_mtime < cutoff_ts]
    if not old_files:
        return

    referenced: set[str] = set()
    async with db_mod.SessionLocal() as session:
        rows = (await session.scalars(select(Review))).all()
        for r in rows:
            for u in r.photo_urls:
                referenced.add(u)

    for fpath in old_files:
        rel = f"/uploads/reviews/{fpath.name}"
        if rel not in referenced:
            try:
                fpath.unlink(missing_ok=True)
            except OSError:
                pass


async def _expire_unpaid_orders_loop() -> None:
    """Раз в 5 минут отменяет неоплаченные заказы старше TTL и очищает брошенные временные загрузки."""
    ticks = 0
    while True:
        await asyncio.sleep(300)
        ticks += 1
        try:
            async with db_mod.SessionLocal() as session:
                cancelled = await expire_stale_unpaid_orders(session)
            if cancelled:
                logger.info("Отменено просроченных неоплаченных заказов: %s", cancelled)
            if ticks % 12 == 0:
                await _cleanup_orphan_review_photos()
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Сбой автоотмены просроченных заказов")


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    settings.validate_production_settings()
    await _ensure_schema_columns()
    async with SessionLocal() as session:
        await seed_initial_data(session)
    await start_bot_polling_if_configured()
    await ensure_max_webhook_registered()
    expire_task = asyncio.create_task(_expire_unpaid_orders_loop())
    try:
        yield
    finally:
        expire_task.cancel()
        try:
            await expire_task
        except asyncio.CancelledError:
            pass
        await stop_bot_polling()
        await engine.dispose()


app = FastAPI(
    title="OREXA API",
    version="1.0.0",
    docs_url="/api/docs" if settings.app_env != "production" else None,
    redoc_url=None,
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[settings.webapp_public_url, "http://localhost:5173", "http://127.0.0.1:5173"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

uploads_dir = BACKEND_DIR / "uploads"
uploads_dir.mkdir(parents=True, exist_ok=True)
app.mount("/uploads", StaticFiles(directory=str(uploads_dir)), name="uploads")

brand_dir = PROJECT_ROOT / "assets" / "brand"
if brand_dir.exists():
    app.mount("/assets/brand", StaticFiles(directory=str(brand_dir)), name="brand")

products_assets_dir = PROJECT_ROOT / "assets" / "products"
if products_assets_dir.exists():
    app.mount("/assets/products", StaticFiles(directory=str(products_assets_dir)), name="product-assets")

app.include_router(catalog.router)
app.include_router(settings_router.router)
app.include_router(auth.router)
app.include_router(geocode.router)
app.include_router(orders.router)
app.include_router(profile.router)
app.include_router(admin.router)
app.include_router(max_webhook.router)


@app.get("/api/health")
async def health_check() -> dict[str, str]:
    return {"status": "ok", "service": "orexa-backend"}


# На продакшене единый сервер раздаёт собранную статику frontend/dist для / и /admin
frontend_dist = PROJECT_ROOT / "frontend" / "dist"
if frontend_dist.exists() and (frontend_dist / "assets").exists():
    app.mount("/assets", StaticFiles(directory=str(frontend_dist / "assets")), name="frontend-assets")

    @app.get("/{full_path:path}", include_in_schema=False)
    async def serve_spa(full_path: str) -> FileResponse:
        if full_path.startswith("api/"):
            from fastapi import HTTPException
            raise HTTPException(status_code=404, detail="API endpoint not found")
        candidate = (frontend_dist / full_path).resolve()
        if full_path and candidate.is_file() and candidate.is_relative_to(frontend_dist.resolve()):
            return FileResponse(str(candidate))
        return FileResponse(str(frontend_dist / "index.html"))
