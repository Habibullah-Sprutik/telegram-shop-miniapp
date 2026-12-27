from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Product, Review


async def recalculate_product_rating(db: AsyncSession, product_id: int) -> None:
    """
    Пересчитывает средний рейтинг товара (умноженный на 10 в целых числах, напр. 48 = 4.8)
    и число одобренных отзывов строго по таблице reviews со статусом 'approved'.
    """
    product = await db.get(Product, product_id)
    if product is None:
        return

    row = (
        await db.execute(
            select(func.count(Review.id), func.coalesce(func.sum(Review.rating), 0)).where(
                Review.product_id == product_id,
                Review.status == "approved",
            )
        )
    ).one()

    count_approved = int(row[0] or 0)
    sum_ratings = int(row[1] or 0)

    product.reviews_count = count_approved
    if count_approved > 0:
        # Округление до десятых в целых числах: round((sum / count) * 10)
        product.rating_avg_x10 = (sum_ratings * 10 + (count_approved // 2)) // count_approved
    else:
        product.rating_avg_x10 = 0

    await db.commit()
