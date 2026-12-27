from collections.abc import AsyncGenerator
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy import DateTime
from sqlalchemy.orm import DeclarativeBase
from sqlalchemy.types import TypeDecorator

from app.config import BACKEND_DIR, settings


def normalize_ru(value: str | None) -> str:
    """Нормализация русского текста для поиска: нижний регистр и е = ё."""
    if not value:
        return ""
    return value.lower().replace("ё", "е").strip()


def digits_only(value: str | None) -> str:
    """Оставляет только цифры для удобного поиска заказов по номеру телефона в любом формате."""
    if not value:
        return ""
    return "".join(ch for ch in value if ch.isdigit())


class Base(DeclarativeBase):
    pass


class UTCDateTime(TypeDecorator[datetime]):
    """
    SQLite отдаёт даты без часового пояса. Все даты в базе хранятся в UTC,
    поэтому при чтении явно возвращаем UTC: в JSON уходит «+00:00», и браузер, этикетка
    и сравнения показывают правильное время.
    """

    impl = DateTime
    cache_ok = True

    def load_dialect_impl(self, dialect: Any) -> Any:
        return dialect.type_descriptor(DateTime(timezone=True))

    def process_bind_param(self, value: datetime | None, dialect: Any) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)

    def process_result_value(self, value: datetime | None, dialect: Any) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)


def _attach_sqlite_pragmas(engine: AsyncEngine) -> None:
    @event.listens_for(engine.sync_engine, "connect")
    def _on_connect(dbapi_conn: Any, _connection_record: Any) -> None:
        dbapi_conn.create_function("norm_ru", 1, normalize_ru)
        dbapi_conn.create_function("digits_only", 1, digits_only)
        cursor = dbapi_conn.cursor()
        cursor.execute("PRAGMA journal_mode=WAL;")
        cursor.execute("PRAGMA synchronous=NORMAL;")
        cursor.execute("PRAGMA foreign_keys=ON;")
        cursor.execute("PRAGMA busy_timeout=15000;")
        cursor.execute("PRAGMA cache_size=-32000;")
        cursor.close()


def create_db_engine(database_url: str | None = None) -> AsyncEngine:
    (BACKEND_DIR / "data").mkdir(parents=True, exist_ok=True)
    url = database_url or settings.database_url
    eng = create_async_engine(url, future=True)
    if url.startswith("sqlite"):
        _attach_sqlite_pragmas(eng)
    return eng


engine = create_db_engine()
SessionLocal = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    async with SessionLocal() as session:
        yield session
