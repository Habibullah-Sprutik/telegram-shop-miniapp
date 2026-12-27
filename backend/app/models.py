from datetime import datetime, timezone
import json

from sqlalchemy import BigInteger, Boolean, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base, UTCDateTime


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Category(Base):
    __tablename__ = "categories"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    slug: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    products: Mapped[list["Product"]] = relationship(back_populates="category")


class Product(Base):
    __tablename__ = "products"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    category_id: Mapped[int] = mapped_column(ForeignKey("categories.id", ondelete="RESTRICT"), index=True, nullable=False)
    slug: Mapped[str] = mapped_column(String(120), unique=True, index=True, nullable=False)
    name: Mapped[str] = mapped_column(String(300), index=True, nullable=False)
    short_description: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    composition: Mapped[str] = mapped_column(String(1500), default="", nullable=False)
    shelf_life: Mapped[str] = mapped_column(String(500), default="", nullable=False)

    # "weight" — цена за 100 г, остаток в граммах; "piece" — цена за 1 шт., остаток в штуках
    unit_type: Mapped[str] = mapped_column(String(16), default="weight", nullable=False)
    price_per_unit_rub: Mapped[int] = mapped_column(Integer, nullable=False)
    old_price_per_unit_rub: Mapped[int | None] = mapped_column(Integer, nullable=True)
    stock_quantity: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    allow_jar_packaging: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    images_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)

    popularity_score: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    rating_avg_x10: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    reviews_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, nullable=False)

    category: Mapped["Category"] = relationship(back_populates="products")
    reviews: Mapped[list["Review"]] = relationship(back_populates="product")

    @property
    def images(self) -> list[str]:
        try:
            parsed = json.loads(self.images_json)
            return [str(x) for x in parsed] if isinstance(parsed, list) else []
        except (ValueError, TypeError):
            return []

    @property
    def in_stock(self) -> bool:
        if self.unit_type == "weight":
            return self.stock_quantity >= 100
        return self.stock_quantity >= 1

    @property
    def price_per_kg_rub(self) -> int | None:
        if self.unit_type == "weight":
            return self.price_per_unit_rub * 10
        return None

    @property
    def discount_percent(self) -> int:
        if self.old_price_per_unit_rub and self.old_price_per_unit_rub > self.price_per_unit_rub > 0:
            diff = self.old_price_per_unit_rub - self.price_per_unit_rub
            return max(1, min(95, (diff * 100) // self.old_price_per_unit_rub))
        return 0


class ShopSettings(Base):
    __tablename__ = "shop_settings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    jar_500g_price_rub: Mapped[int] = mapped_column(Integer, default=40, nullable=False)
    jar_1kg_price_rub: Mapped[int] = mapped_column(Integer, default=50, nullable=False)

    yanino_free_delivery_from_rub: Mapped[int] = mapped_column(Integer, default=700, nullable=False)
    yanino_delivery_fee_rub: Mapped[int] = mapped_column(Integer, default=150, nullable=False)
    yanino_min_order_rub: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    pickup_enabled: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    pickup_address: Mapped[str] = mapped_column(String(300), default="", nullable=False)

    ozon_url: Mapped[str] = mapped_column(String(300), default="https://ozon.ru/s/orexa", nullable=False)
    wb_url: Mapped[str] = mapped_column(String(300), default="", nullable=False)

    charity_percent: Mapped[int] = mapped_column(Integer, default=5, nullable=False)
    bonus_cashback_percent: Mapped[int] = mapped_column(Integer, default=5, nullable=False)
    max_bonus_pay_percent: Mapped[int] = mapped_column(Integer, default=30, nullable=False)
    referral_inviter_bonus_rub: Mapped[int] = mapped_column(Integer, default=100, nullable=False)
    referral_friend_bonus_rub: Mapped[int] = mapped_column(Integer, default=100, nullable=False)

    # "demo" | "tbank_test" | "tbank_live"
    payment_mode: Mapped[str] = mapped_column(String(24), default="demo", nullable=False)
    tbank_send_receipt: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    tbank_taxation: Mapped[str] = mapped_column(String(32), default="usn_income", nullable=False)
    tbank_vat: Mapped[str] = mapped_column(String(16), default="none", nullable=False)
    reviews_channel_id: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    tg_channel_url: Mapped[str] = mapped_column(String(300), default="https://t.me/orexa_channel", nullable=False)
    max_channel_url: Mapped[str] = mapped_column(
        String(300),
        default="https://max.ru/join/orexa_channel",
        nullable=False,
    )
    max_bot_url: Mapped[str] = mapped_column(
        String(300),
        default="https://max.ru/orexa_max_bot",
        nullable=False,
    )
    support_tg_username: Mapped[str] = mapped_column(String(100), default="", nullable=False)
    support_forum_chat_id: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    seller_legal_name: Mapped[str] = mapped_column(
        String(200), default="ИП Соколов Артём Андреевич", nullable=False
    )
    seller_inn: Mapped[str] = mapped_column(String(20), default="781012345678", nullable=False)
    seller_ogrnip: Mapped[str] = mapped_column(String(24), default="324784700012345", nullable=False)


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    # Для пользователей Telegram: положительный tg_id; для пользователей MAX: отрицательный (-max_user_id), чтобы не пересекаться
    tg_id: Mapped[int] = mapped_column(BigInteger, unique=True, index=True, nullable=False)
    platform: Mapped[str] = mapped_column(String(16), default="telegram", nullable=False)
    max_user_id: Mapped[int | None] = mapped_column(BigInteger, unique=True, index=True, nullable=True)
    username: Mapped[str | None] = mapped_column(String(100), nullable=True)
    first_name: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    phone: Mapped[str | None] = mapped_column(String(32), nullable=True)

    referred_by_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    referral_reward_granted: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    bonus_balance_rub: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    charity_total_rub: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    support_topic_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    saved_cart_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    saved_cart_updated_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    last_seen_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), default=utcnow, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, nullable=False)


class SavedAddress(Base):
    __tablename__ = "saved_addresses"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False)
    address_line: Mapped[str] = mapped_column(String(300), nullable=False)
    comment: Mapped[str] = mapped_column(String(300), default="", nullable=False)
    latitude: Mapped[str | None] = mapped_column(String(32), nullable=True)
    longitude: Mapped[str | None] = mapped_column(String(32), nullable=True)
    is_default: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, nullable=False)


class Order(Base):
    __tablename__ = "orders"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    order_number: Mapped[str] = mapped_column(String(32), unique=True, index=True, nullable=False)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), index=True, nullable=True)

    customer_name: Mapped[str] = mapped_column(String(150), nullable=False)
    customer_phone: Mapped[str] = mapped_column(String(32), nullable=False)
    delivery_method: Mapped[str] = mapped_column(String(32), default="courier_yanino", nullable=False)
    delivery_address: Mapped[str] = mapped_column(String(350), default="", nullable=False)
    comment: Mapped[str] = mapped_column(String(500), default="", nullable=False)

    items_subtotal_rub: Mapped[int] = mapped_column(Integer, nullable=False)
    packaging_total_rub: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    delivery_fee_rub: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    bonus_spent_rub: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    total_payable_rub: Mapped[int] = mapped_column(Integer, nullable=False)

    charity_amount_rub: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    bonus_earned_rub: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    payment_status: Mapped[str] = mapped_column(String(24), default="pending", index=True, nullable=False)
    order_status: Mapped[str] = mapped_column(String(24), default="new", index=True, nullable=False)

    tbank_payment_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    payment_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    invoice_issued_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    payment_url_created_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    ozon_invoice_tg_msg_id: Mapped[int | None] = mapped_column(Integer, nullable=True)

    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, nullable=False)
    paid_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)

    user: Mapped["User | None"] = relationship()
    items: Mapped[list["OrderItem"]] = relationship(back_populates="order", cascade="all, delete-orphan")


class OrderItem(Base):
    __tablename__ = "order_items"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id", ondelete="CASCADE"), index=True, nullable=False)
    product_id: Mapped[int | None] = mapped_column(ForeignKey("products.id", ondelete="SET NULL"), nullable=True)

    product_name_snapshot: Mapped[str] = mapped_column(String(200), nullable=False)
    unit_type: Mapped[str] = mapped_column(String(16), nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)  # граммы (100, 200...) или штуки (1, 2...)
    unit_price_rub: Mapped[int] = mapped_column(Integer, nullable=False)

    # "bag" | "jar_500g" | "jar_1kg"
    packaging_type: Mapped[str] = mapped_column(String(24), default="bag", nullable=False)
    packaging_price_rub: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    line_total_rub: Mapped[int] = mapped_column(Integer, nullable=False)

    order: Mapped["Order"] = relationship(back_populates="items")


class BonusLedger(Base):
    __tablename__ = "bonus_ledger"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False)
    order_id: Mapped[int | None] = mapped_column(ForeignKey("orders.id", ondelete="SET NULL"), nullable=True)
    amount_rub: Mapped[int] = mapped_column(Integer, nullable=False)  # + начисление / - списание
    reason: Mapped[str] = mapped_column(String(200), nullable=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, nullable=False)


class Review(Base):
    __tablename__ = "reviews"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id", ondelete="CASCADE"), index=True, nullable=False)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id", ondelete="CASCADE"), nullable=False)

    author_name: Mapped[str] = mapped_column(String(120), nullable=False)
    author_username: Mapped[str | None] = mapped_column(String(80), nullable=True)
    author_platform: Mapped[str] = mapped_column(String(16), default="telegram", nullable=False)
    rating: Mapped[int] = mapped_column(Integer, nullable=False)  # 1..5
    text: Mapped[str] = mapped_column(Text, default="", nullable=False)
    photo_url: Mapped[str | None] = mapped_column(String(300), nullable=True)
    photos_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)

    # "pending" | "approved" | "rejected"
    status: Mapped[str] = mapped_column(String(24), default="pending", index=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, nullable=False)

    product: Mapped["Product"] = relationship(back_populates="reviews")

    @property
    def photo_urls(self) -> list[str]:
        try:
            parsed = json.loads(self.photos_json or "[]")
            if isinstance(parsed, list):
                clean = [str(x) for x in parsed if x]
                if clean:
                    return clean[:5]
        except (ValueError, TypeError):
            pass
        return [self.photo_url] if self.photo_url else []
