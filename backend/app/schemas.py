from datetime import datetime
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class CategoryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    slug: str
    name: str
    sort_order: int


class ProductListItemOut(BaseModel):
    id: int
    category_id: int
    category_slug: str
    category_name: str
    slug: str
    name: str
    short_description: str
    unit_type: Literal["weight", "piece"]
    price_per_unit_rub: int
    old_price_per_unit_rub: int | None = None
    discount_percent: int = 0
    price_per_kg_rub: int | None
    stock_quantity: int
    in_stock: bool
    allow_jar_packaging: bool
    images: list[str]
    popularity_score: int
    rating_avg_x10: int
    reviews_count: int


class ReviewOut(BaseModel):
    id: int
    review_number: int = 0
    author_name: str
    author_username: str | None = None
    author_platform: str = "telegram"
    order_number: str = ""
    purchased_label: str = ""
    rating: int
    text: str
    photo_url: str | None
    photo_urls: list[str] = Field(default_factory=list)
    created_at: datetime


class ProductDetailOut(ProductListItemOut):
    description: str
    composition: str
    shelf_life: str
    reviews: list[ReviewOut]


class PublicSettingsOut(BaseModel):
    jar_500g_price_rub: int
    jar_1kg_price_rub: int
    yanino_free_delivery_from_rub: int
    yanino_delivery_fee_rub: int
    yanino_min_order_rub: int
    pickup_enabled: bool
    pickup_address: str
    ozon_url: str
    wb_url: str
    charity_percent: int
    bonus_cashback_percent: int
    max_bonus_pay_percent: int
    referral_inviter_bonus_rub: int
    referral_friend_bonus_rub: int
    support_tg_username: str = ""
    bot_username: str = "orexa_shop_bot"
    max_bot_username: str = "orexa_max_bot"
    reviews_channel_url: str = ""
    tg_channel_url: str = "https://t.me/orexa_channel"
    max_channel_url: str = "https://max.ru/join/orexa_channel"
    max_bot_url: str = "https://max.ru/orexa_max_bot"
    seller_legal_name: str = ""
    seller_inn: str = ""
    seller_ogrnip: str = ""


class AdminLoginRequest(BaseModel):
    login: str
    password: str


class AdminVerify2FARequest(BaseModel):
    challenge_id: str
    code: str


class AdminMagicLinkAuthRequest(BaseModel):
    magic_token: str


class AdminTelegramAuthRequest(BaseModel):
    init_data: str


class AdminTokenResponse(BaseModel):
    access_token: str = ""
    token_type: str = "bearer"
    role: str = "admin"
    requires_2fa: bool = False
    challenge_id: str = ""


# --- Корзина и Заказы ---

PackagingType = Literal["bag", "jar_500g", "jar_1kg"]
DeliveryMethodType = Literal["courier_yanino", "pickup_yanino", "ozon_russia"]


class CartItemInput(BaseModel):
    product_id: int
    quantity: int = Field(gt=0, description="Граммы (100, 200...) для весовых или штуки (1, 2...) для штучных")
    packaging_type: PackagingType = "bag"


class CartQuoteRequest(BaseModel):
    items: list[CartItemInput] = Field(min_length=1, max_length=100)
    delivery_method: DeliveryMethodType = "courier_yanino"
    use_bonuses: bool = False


class CartLineQuoteOut(BaseModel):
    product_id: int
    product_name: str
    unit_type: Literal["weight", "piece"]
    quantity: int
    unit_price_rub: int
    item_cost_rub: int
    packaging_type: PackagingType
    packaging_units_count: int
    packaging_price_rub: int
    line_total_rub: int


class CartQuoteOut(BaseModel):
    lines: list[CartLineQuoteOut]
    items_subtotal_rub: int
    packaging_total_rub: int
    goods_total_rub: int
    delivery_fee_rub: int
    amount_to_free_delivery_rub: int
    available_bonus_rub: int
    bonus_spent_rub: int
    total_payable_rub: int
    charity_amount_rub: int
    bonus_earned_rub: int


class CreateOrderRequest(CartQuoteRequest):
    customer_name: str = Field(min_length=1, max_length=150)
    customer_phone: str = Field(min_length=6, max_length=32)
    delivery_address: str = Field(default="", max_length=350)
    comment: str = Field(default="", max_length=500)
    save_address: bool = True

    @field_validator("customer_name")
    @classmethod
    def validate_customer_name(cls, value: str) -> str:
        cleaned = " ".join((value or "").split())
        if not cleaned:
            raise ValueError("Укажите имя получателя")
        return cleaned

    @field_validator("customer_phone")
    @classmethod
    def validate_phone_digits(cls, value: str) -> str:
        digits = re.sub(r"\D+", "", value or "")
        if len(digits) < 10 or len(digits) > 15:
            raise ValueError("Введите корректный номер телефона (10–11 цифр)")
        return value.strip()


class OrderItemOut(BaseModel):
    id: int
    product_id: int | None
    product_name_snapshot: str
    unit_type: str
    quantity: int
    unit_price_rub: int
    packaging_type: str
    packaging_price_rub: int
    line_total_rub: int


class OrderOut(BaseModel):
    id: int
    order_number: str
    customer_name: str
    customer_phone: str
    delivery_method: str
    delivery_address: str
    comment: str
    items_subtotal_rub: int
    packaging_total_rub: int
    delivery_fee_rub: int
    bonus_spent_rub: int
    total_payable_rub: int
    charity_amount_rub: int
    bonus_earned_rub: int
    payment_status: str
    order_status: str
    payment_url: str | None
    tbank_payment_id: str | None = None
    created_at: datetime
    paid_at: datetime | None
    total_weight_grams: int = 0
    buyer_platform: str = "telegram"
    buyer_tg_id: int | None = None
    buyer_max_user_id: int | None = None
    buyer_tg_username: str | None = None
    items: list[OrderItemOut]


class UpdateOrderContactRequest(BaseModel):
    customer_name: str = Field(min_length=1, max_length=150)
    customer_phone: str = Field(min_length=6, max_length=32)
    delivery_address: str = Field(default="", max_length=350)
    comment: str = Field(default="", max_length=500)

    @field_validator("customer_name")
    @classmethod
    def validate_customer_name(cls, value: str) -> str:
        cleaned = " ".join((value or "").split())
        if not cleaned:
            raise ValueError("Укажите имя получателя")
        return cleaned

    @field_validator("customer_phone")
    @classmethod
    def validate_phone_digits(cls, value: str) -> str:
        digits = re.sub(r"\D+", "", value or "")
        if len(digits) < 10 or len(digits) > 15:
            raise ValueError("Введите корректный номер телефона (10–11 цифр)")
        return value.strip()


# --- Личный кабинет покупателя, Адреса и Отзывы ---


class SavedAddressOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    address_line: str
    comment: str
    is_default: bool


class SavedAddressCreateRequest(BaseModel):
    address_line: str = Field(min_length=4, max_length=300)
    comment: str = Field(default="", max_length=300)
    is_default: bool = True


class BonusLedgerItemOut(BaseModel):
    id: int
    amount_rub: int
    reason: str
    created_at: datetime


class UserReviewSummaryOut(BaseModel):
    id: int
    order_id: int
    product_id: int
    product_name: str
    rating: int
    text: str
    photo_url: str | None
    photo_urls: list[str] = Field(default_factory=list)
    status: str
    created_at: datetime


class BuyerProfileOut(BaseModel):
    tg_id: int
    platform: str = "telegram"
    first_name: str
    username: str | None
    phone: str | None
    bonus_balance_rub: int
    charity_total_rub: int
    referral_link: str
    referral_inviter_bonus_rub: int
    referral_friend_bonus_rub: int
    bonus_cashback_percent: int
    addresses: list[SavedAddressOut]
    bonus_history: list[BonusLedgerItemOut]
    orders: list[OrderOut]
    my_reviews: list[UserReviewSummaryOut]


class RepeatOrderItemOut(BaseModel):
    product: ProductListItemOut
    quantity: int
    packaging_type: PackagingType


class RepeatOrderResponse(BaseModel):
    added_items: list[RepeatOrderItemOut]
    unavailable_names: list[str]


class CreateReviewRequest(BaseModel):
    order_id: int
    product_id: int
    rating: int = Field(ge=1, le=5)
    text: str = Field(default="", max_length=1000)
    photo_url: str | None = Field(default=None, max_length=300)
    photo_urls: list[str] = Field(default_factory=list, max_length=5)
    show_username: bool = False


class SyncSavedCartRequest(BaseModel):
    items: list[CartItemInput] = Field(default_factory=list, max_length=100)


class AdminOzonShippingQuoteRequest(BaseModel):
    delivery_fee_rub: int = Field(ge=0, le=50_000)


# --- Веб-админка продавца (/api/admin/*) ---


class AdminCategoryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    slug: str
    name: str
    sort_order: int
    is_active: bool


class AdminCategoryCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    slug: str | None = Field(default=None, max_length=64)
    sort_order: int = 100
    is_active: bool = True


class AdminCategoryUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    sort_order: int | None = None
    is_active: bool | None = None


class AdminProductOut(ProductListItemOut):
    description: str
    composition: str
    shelf_life: str
    is_active: bool


class AdminProductUpsert(BaseModel):
    category_id: int
    name: str = Field(min_length=1, max_length=300)
    slug: str | None = Field(default=None, max_length=120)
    short_description: str = Field(default="", max_length=500)
    description: str = Field(default="", max_length=10000)
    composition: str = Field(default="", max_length=1500)
    shelf_life: str = Field(default="", max_length=500)
    unit_type: Literal["weight", "piece"] = "weight"
    price_per_unit_rub: int = Field(ge=1, le=1_000_000)
    old_price_per_unit_rub: int | None = Field(default=None, ge=0, le=1_000_000)
    stock_quantity: int = Field(ge=0, le=10_000_000)
    allow_jar_packaging: bool = True
    images: list[str] = Field(default_factory=list)
    popularity_score: int = Field(default=50, ge=0, le=100_000)
    is_active: bool = True


class AdminOrderStatusPatch(BaseModel):
    order_status: Literal["new", "assembling", "delivering", "completed", "cancelled"]


class AdminReviewOut(BaseModel):
    id: int
    order_id: int
    order_number: str
    product_id: int
    product_name: str
    author_name: str
    author_username: str | None = None
    author_platform: str = "telegram"
    rating: int
    text: str
    photo_url: str | None
    photo_urls: list[str] = Field(default_factory=list)
    status: str
    created_at: datetime


class AdminReviewModerationPatch(BaseModel):
    status: Literal["approved", "rejected"]


TaxationType = Literal["osn", "usn_income", "usn_income_outcome", "patent", "envd", "esn"]
VatType = Literal["none", "vat0", "vat5", "vat7", "vat10", "vat20", "vat22"]


class AdminShopSettingsData(PublicSettingsOut):
    payment_mode: Literal["demo", "tbank_test", "tbank_live"]
    tbank_send_receipt: bool = False
    tbank_taxation: TaxationType = "usn_income"
    tbank_vat: VatType = "none"
    reviews_channel_id: str = Field(default="", max_length=120)
    support_forum_chat_id: str = Field(default="", max_length=64)
    tbank_keys_configured: bool = False


class AdminShopSettingsUpdate(BaseModel):
    jar_500g_price_rub: int = Field(ge=0, le=10_000)
    jar_1kg_price_rub: int = Field(ge=0, le=10_000)
    yanino_free_delivery_from_rub: int = Field(ge=0, le=100_000)
    yanino_delivery_fee_rub: int = Field(ge=0, le=10_000)
    yanino_min_order_rub: int = Field(ge=0, le=100_000)
    pickup_enabled: bool
    pickup_address: str = Field(default="", max_length=300)
    ozon_url: str = Field(default="", max_length=300)
    wb_url: str = Field(default="", max_length=300)
    charity_percent: int = Field(ge=0, le=100)
    bonus_cashback_percent: int = Field(ge=0, le=100)
    max_bonus_pay_percent: int = Field(ge=0, le=90)
    referral_inviter_bonus_rub: int = Field(ge=0, le=10_000)
    referral_friend_bonus_rub: int = Field(ge=0, le=10_000)
    payment_mode: Literal["demo", "tbank_test", "tbank_live"]
    tbank_send_receipt: bool = False
    tbank_taxation: TaxationType = "usn_income"
    tbank_vat: VatType = "none"
    reviews_channel_id: str = Field(default="", max_length=120)
    tg_channel_url: str = Field(default="https://t.me/orexa_channel", max_length=300)
    max_channel_url: str = Field(
        default="https://max.ru/join/orexa_channel", max_length=300
    )
    max_bot_url: str = Field(default="https://max.ru/orexa_max_bot", max_length=300)
    support_tg_username: str = Field(default="", max_length=100)
    support_forum_chat_id: str = Field(default="", max_length=64)
    seller_legal_name: str = Field(default="", max_length=200)
    seller_inn: str = Field(default="", max_length=20)
    seller_ogrnip: str = Field(default="", max_length=24)

    @field_validator("seller_inn")
    @classmethod
    def validate_seller_inn(cls, value: str) -> str:
        cleaned = (value or "").strip()
        if cleaned and (not cleaned.isascii() or not cleaned.isdigit() or len(cleaned) not in (10, 12)):
            raise ValueError("ИНН должен содержать 10 или 12 цифр")
        return cleaned

    @field_validator("seller_ogrnip")
    @classmethod
    def validate_seller_ogrnip(cls, value: str) -> str:
        cleaned = (value or "").strip()
        if cleaned and (not cleaned.isascii() or not cleaned.isdigit() or len(cleaned) not in (13, 15)):
            raise ValueError("ОГРНИП / ОГРН должен содержать 15 (или 13) цифр")
        return cleaned

    @field_validator("ozon_url", "wb_url", "tg_channel_url", "max_channel_url", "max_bot_url")
    @classmethod
    def validate_marketplace_url(cls, value: str) -> str:
        cleaned = (value or "").strip()
        if cleaned and not cleaned.lower().startswith("https://"):
            raise ValueError("Ссылка должна начинаться с https://")
        return cleaned

    @field_validator("support_forum_chat_id")
    @classmethod
    def validate_forum_chat_id(cls, value: str) -> str:
        cleaned = (value or "").strip()
        if cleaned and not re.fullmatch(r"-?\d+", cleaned):
            raise ValueError("ID группы поддержки должен быть числовым (например -1001234567890) или пустым")
        return cleaned


class TopProductStatOut(BaseModel):
    product_id: int
    product_name: str
    orders_count: int
    revenue_rub: int


class AdminStatsOut(BaseModel):
    paid_orders_count: int
    active_orders_count: int
    awaiting_ozon_quote_count: int = 0
    total_revenue_rub: int
    today_revenue_rub: int
    total_charity_rub: int
    pending_reviews_count: int
    low_stock_products: list[AdminProductOut]
    top_products: list[TopProductStatOut]


class SavedCartLineOut(BaseModel):
    product_id: int
    product_name: str
    unit_type: str
    quantity: int
    packaging_type: str
    line_total_rub: int


class AdminSavedCartUserOut(BaseModel):
    user_id: int
    platform: str
    tg_id: int
    max_user_id: int | None = None
    first_name: str
    username: str | None = None
    phone: str | None = None
    cart_total_rub: int
    cart_weight_grams: int
    cart_updated_at: datetime | None = None
    last_seen_at: datetime | None = None
    items: list[SavedCartLineOut]


class AdminRecentUserOut(BaseModel):
    user_id: int
    platform: str
    tg_id: int
    max_user_id: int | None = None
    first_name: str
    username: str | None = None
    phone: str | None = None
    bonus_balance_rub: int
    paid_orders_count: int
    total_spent_rub: int = 0
    purchased_summary: str = ""
    last_seen_at: datetime | None = None
    created_at: datetime


class AdminAudienceOut(BaseModel):
    total_users: int
    telegram_users: int
    max_users: int
    active_24h: int
    active_7d: int
    saved_carts_count: int
    saved_carts_total_rub: int
    saved_carts: list[AdminSavedCartUserOut]
    recent_users: list[AdminRecentUserOut]
