from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.database import get_db, normalize_ru
from app.models import Category, Order, OrderItem, Product, Review
from app.schemas import CategoryOut, ProductDetailOut, ProductListItemOut, ReviewOut

router = APIRouter(prefix="/api", tags=["catalog"])


def _parse_numeric_id(raw: str) -> int | None:
    """Только ASCII-цифры разумной длины: '²'.isdigit() истинно, но int() падает, а огромные числа ломают SQLite."""
    value = raw.strip()
    if value.isascii() and value.isdigit() and len(value) <= 12:
        return int(value)
    return None


def _to_list_item(product: Product) -> ProductListItemOut:
    return ProductListItemOut(
        id=product.id,
        category_id=product.category_id,
        category_slug=product.category.slug,
        category_name=product.category.name,
        slug=product.slug,
        name=product.name,
        short_description=product.short_description,
        unit_type=product.unit_type,  # type: ignore[arg-type]
        price_per_unit_rub=product.price_per_unit_rub,
        old_price_per_unit_rub=product.old_price_per_unit_rub,
        discount_percent=product.discount_percent,
        price_per_kg_rub=product.price_per_kg_rub,
        stock_quantity=product.stock_quantity,
        in_stock=product.in_stock,
        allow_jar_packaging=product.allow_jar_packaging,
        images=product.images,
        popularity_score=product.popularity_score,
        rating_avg_x10=product.rating_avg_x10,
        reviews_count=product.reviews_count,
    )


@router.get("/categories", response_model=list[CategoryOut])
async def list_categories(db: AsyncSession = Depends(get_db)) -> list[CategoryOut]:
    stmt = (
        select(Category)
        .where(Category.is_active.is_(True))
        .order_by(Category.sort_order.asc(), Category.id.asc())
    )
    rows = (await db.scalars(stmt)).all()
    return [CategoryOut.model_validate(cat) for cat in rows]


@router.get("/products", response_model=list[ProductListItemOut])
async def list_products(
    category: str | None = Query(default=None, description="Slug или ID категории"),
    q: str | None = Query(default=None, max_length=120, description="Поиск по названию/описанию (е = ё)"),
    in_stock_only: bool = Query(default=False, description="Только товары в наличии"),
    sort: Literal["popular", "price_asc", "price_desc"] = Query(default="popular"),
    db: AsyncSession = Depends(get_db),
) -> list[ProductListItemOut]:
    in_stock_expr = case(
        (
            ((Product.unit_type == "weight") & (Product.stock_quantity >= 100))
            | ((Product.unit_type == "piece") & (Product.stock_quantity >= 1)),
            0,
        ),
        else_=1,
    )

    stmt = (
        select(Product)
        .join(Category, Product.category_id == Category.id)
        .options(selectinload(Product.category))
        .where(Product.is_active.is_(True), Category.is_active.is_(True))
    )

    if category:
        cat_clean = category.strip()
        cat_id = _parse_numeric_id(cat_clean)
        if cat_id is not None:
            stmt = stmt.where(Product.category_id == cat_id)
        else:
            stmt = stmt.where(Category.slug == cat_clean)

    if q and q.strip():
        tokens = [tok for tok in normalize_ru(q).split() if tok]
        if tokens:
            stmt = stmt.where(
                and_(
                    *[
                        or_(
                            func.norm_ru(Product.name).contains(tok),
                            func.norm_ru(Product.short_description).contains(tok),
                            func.norm_ru(Product.description).contains(tok),
                            func.norm_ru(Product.composition).contains(tok),
                        )
                        for tok in tokens
                    ]
                )
            )

    if in_stock_only:
        stmt = stmt.where(in_stock_expr == 0)

    if sort == "price_asc":
        stmt = stmt.order_by(in_stock_expr.asc(), Product.price_per_unit_rub.asc(), Product.id.asc())
    elif sort == "price_desc":
        stmt = stmt.order_by(in_stock_expr.asc(), Product.price_per_unit_rub.desc(), Product.id.asc())
    else:
        stmt = stmt.order_by(in_stock_expr.asc(), Product.popularity_score.desc(), Product.id.asc())

    rows = (await db.scalars(stmt)).all()
    return [_to_list_item(p) for p in rows]


def _format_purchased_qty(unit_type: str | None, qty: int | None) -> str:
    if not unit_type or not qty or qty <= 0:
        return ""
    if unit_type == "piece":
        return f"{qty} шт."
    if qty >= 1000 and qty % 1000 == 0:
        return f"{qty // 1000} кг"
    if qty >= 1000 and qty % 100 == 0:
        return f"{qty // 1000},{(qty % 1000) // 100} кг"
    return f"{qty} г"


@router.get("/products/{slug_or_id}", response_model=ProductDetailOut)
async def get_product_detail(
    slug_or_id: str,
    db: AsyncSession = Depends(get_db),
) -> ProductDetailOut:
    stmt = (
        select(Product)
        .join(Category, Product.category_id == Category.id)
        .options(selectinload(Product.category))
        .where(Product.is_active.is_(True), Category.is_active.is_(True))
    )
    product_id = _parse_numeric_id(slug_or_id)
    if product_id is not None:
        stmt = stmt.where(Product.id == product_id)
    else:
        stmt = stmt.where(Product.slug == slug_or_id)

    product = await db.scalar(stmt)
    if product is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Товар не найден")

    rev_stmt = (
        select(Review, Order.order_number, OrderItem.unit_type, func.sum(OrderItem.quantity))
        .join(Order, Review.order_id == Order.id)
        .outerjoin(
            OrderItem,
            and_(OrderItem.order_id == Review.order_id, OrderItem.product_id == Review.product_id),
        )
        .where(Review.product_id == product.id, Review.status == "approved")
        .group_by(Review.id, Order.order_number, OrderItem.unit_type)
        .order_by(Review.created_at.desc())
        .limit(50)
    )
    rev_rows = (await db.execute(rev_stmt)).all()

    # Сквозная порядковая нумерация всех опубликованных отзывов магазина (Отзыв №1, Отзыв №2...)
    seq_map: dict[int, int] = {}
    if rev_rows:
        approved_ids = (
            await db.scalars(select(Review.id).where(Review.status == "approved").order_by(Review.id.asc()))
        ).all()
        seq_map = {rid: idx for idx, rid in enumerate(approved_ids, start=1)}

    base = _to_list_item(product)
    return ProductDetailOut(
        **base.model_dump(),
        description=product.description,
        composition=product.composition,
        shelf_life=product.shelf_life,
        reviews=[
            ReviewOut(
                id=r.id,
                review_number=seq_map.get(r.id, r.id),
                author_name=r.author_name,
                author_username=r.author_username,
                author_platform=getattr(r, "author_platform", "telegram") or "telegram",
                order_number=str(order_num or ""),
                purchased_label=_format_purchased_qty(unit_t, int(total_qty) if total_qty else None),
                rating=r.rating,
                text=r.text,
                photo_url=r.photo_urls[0] if r.photo_urls else r.photo_url,
                photo_urls=r.photo_urls,
                created_at=r.created_at,
            )
            for r, order_num, unit_t, total_qty in rev_rows
        ],
    )
