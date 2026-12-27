import json
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Category, Product, ShopSettings

INITIAL_CATEGORIES = [
    {"slug": "dried-fruits", "name": "Сухофрукты", "sort_order": 10},
    {"slug": "nuts", "name": "Орехи", "sort_order": 20},
    {"slug": "candied", "name": "Цукаты", "sort_order": 30},
    {"slug": "spices", "name": "Специи и приправы", "sort_order": 40},
    {"slug": "honey-seeds-tea", "name": "Мёд, семена, чай", "sort_order": 50},
]

INITIAL_PRODUCTS = [
    {
        "category_slug": "dried-fruits",
        "slug": "kuraga-korolevskaya",
        "name": "Курага королевская крупная",
        "short_description": "Мягкая тёмная курага натуральной сушки без сахара",
        "description": "Отборная крупная курага теневой сушки. Мясистая, сладкая с лёгкой абрикосовой кислинкой, без обработки сиропом.",
        "composition": "Абрикос сушёный без косточки 100%",
        "shelf_life": "12 месяцев при температуре от +5 до +20 °C и влажности до 70%",
        "unit_type": "weight",
        "price_per_unit_rub": 95,
        "stock_quantity": 8000,
        "allow_jar_packaging": True,
        "images": ["/assets/products/kuraga-korolevskaya.jpg"],
        "popularity_score": 95,
    },
    {
        "category_slug": "dried-fruits",
        "slug": "chernosliv-bez-kostochki",
        "name": "Чернослив крупный без косточки",
        "short_description": "Мясистый чернослив без копчения и добавленного сахара",
        "description": "Крупный сладкий чернослив бережной сушки. Отлично подходит к перекусу, кашам и выпечке.",
        "composition": "Слива сушёная без косточки 100%",
        "shelf_life": "12 месяцев в сухом прохладном месте",
        "unit_type": "weight",
        "price_per_unit_rub": 68,
        "stock_quantity": 6500,
        "allow_jar_packaging": True,
        "images": ["/assets/products/chernosliv-bez-kostochki.jpg"],
        "popularity_score": 82,
    },
    {
        "category_slug": "dried-fruits",
        "slug": "finiki-korolevskie-medjool",
        "name": "Финики королевские Маджул",
        "short_description": "Крупные мягкие финики с карамельным вкусом",
        "description": "Отборные финики сорта Medjool с нежной мякотью и насыщенной природной сладостью без глюкозного сиропа.",
        "composition": "Финики сушёные с косточкой 100%",
        "shelf_life": "10 месяцев при температуре от +2 до +15 °C",
        "unit_type": "weight",
        "price_per_unit_rub": 125,
        "stock_quantity": 5000,
        "allow_jar_packaging": True,
        "images": ["/assets/products/finiki-korolevskie-medjool.jpg"],
        "popularity_score": 90,
    },
    {
        "category_slug": "nuts",
        "slug": "mindal-zharenyj",
        "name": "Миндаль золотой обжаренный",
        "short_description": "Крупное цельное ядро бережной сухой обжарки без масла",
        "description": "Хрустящий калифорнийский миндаль сухой обжарки без добавления растительного масла и соли.",
        "composition": "Ядро миндаля обжаренное 100%",
        "shelf_life": "9 месяцев в плотно закрытой таре",
        "unit_type": "weight",
        "price_per_unit_rub": 115,
        "stock_quantity": 7000,
        "allow_jar_packaging": True,
        "images": ["/assets/products/mindal-zharenyj.jpg"],
        "popularity_score": 98,
    },
    {
        "category_slug": "nuts",
        "slug": "keshyu-syroj-w320",
        "name": "Кешью цельный W320",
        "short_description": "Сладковатое сливочное ядро крупного калибра",
        "description": "Крупный отборный кешью калибра W320 без сколов. Нежный сливочный вкус.",
        "composition": "Ядро ореха кешью сушёное 100%",
        "shelf_life": "9 месяцев в сухом тёмном месте",
        "unit_type": "weight",
        "price_per_unit_rub": 130,
        "stock_quantity": 0,  # Тестовая позиция с нулевым остатком (проверка плашки «Нет в наличии»)
        "allow_jar_packaging": True,
        "images": ["/assets/products/keshyu-syroj-w320.jpg"],
        "popularity_score": 88,
    },
    {
        "category_slug": "nuts",
        "slug": "greckij-oreh-babochka",
        "name": "Грецкий орех светлый (бабочка)",
        "short_description": "Свежий урожай, цельные половинки без горечи",
        "description": "Светлые половинки ядра грецкого ореха свежего урожая, очищенные вручную.",
        "composition": "Ядро грецкого ореха 100%",
        "shelf_life": "8 месяцев в прохладном месте",
        "unit_type": "weight",
        "price_per_unit_rub": 89,
        "stock_quantity": 5500,
        "allow_jar_packaging": True,
        "images": ["/assets/products/greckij-oreh-babochka.jpg"],
        "popularity_score": 85,
    },
    {
        "category_slug": "candied",
        "slug": "mango-naturalnoe-bez-sahara",
        "name": "Манго сушёное без сахара",
        "short_description": "Тонкие ароматные ломтики спелого манго",
        "description": "Мягкие солнечные слайсы спелого манго натуральной сушки без добавления белого сахара и красителей.",
        "composition": "Манго спелое сушёное 100%",
        "shelf_life": "12 месяцев при температуре до +22 °C",
        "unit_type": "weight",
        "price_per_unit_rub": 110,
        "stock_quantity": 6000,
        "allow_jar_packaging": True,
        "images": ["/assets/products/mango-naturalnoe-bez-sahara.jpg"],
        "popularity_score": 96,
    },
    {
        "category_slug": "spices",
        "slug": "priprava-dlya-plova",
        "name": "Сбор специй для узбекского плова",
        "short_description": "Ароматная смесь с цельной зирой, барбарисом и шафраном",
        "description": "Сбалансированный восточный сбор свежего помола без соли и усилителей вкуса.",
        "composition": "Зира горная, барбарис чёрный и красный, кориандр, куркума, паприка сладкая",
        "shelf_life": "18 месяцев в герметичной упаковке",
        "unit_type": "weight",
        "price_per_unit_rub": 75,
        "stock_quantity": 4000,
        "allow_jar_packaging": True,
        "images": ["/assets/products/priprava-dlya-plova.jpg"],
        "popularity_score": 79,
    },
    {
        "category_slug": "honey-seeds-tea",
        "slug": "med-gornyj-raznotrave-350g",
        "name": "Мёд горное разнотравье (стекло 350 г)",
        "short_description": "Натуральный цветочный мёд в стеклянной баночке",
        "description": "Душистый зрелый горный мёд без прогрева и пастеризации, фасованный в стеклянную банку.",
        "composition": "Мёд натуральный цветочный 100%",
        "shelf_life": "24 месяца при температуре до +20 °C",
        "unit_type": "piece",
        "price_per_unit_rub": 420,
        "stock_quantity": 18,
        "allow_jar_packaging": False,
        "images": ["/assets/products/med-gornyj-raznotrave-350g.jpg"],
        "popularity_score": 84,
    },
    {
        "category_slug": "honey-seeds-tea",
        "slug": "semena-chia-chernye",
        "name": "Семена чиа отборные",
        "short_description": "Чистые семена для завтраков, пудингов и смузи",
        "description": "Высокоочищенные семена чиа премиального качества без сорных примесей.",
        "composition": "Семена чиа 100%",
        "shelf_life": "18 месяцев в сухом месте",
        "unit_type": "weight",
        "price_per_unit_rub": 59,
        "stock_quantity": 4500,
        "allow_jar_packaging": True,
        "images": ["/assets/products/semena-chia-chernye.jpg"],
        "popularity_score": 75,
    },
]


async def seed_initial_data(session: AsyncSession) -> None:
    settings_row = await session.get(ShopSettings, 1)
    if settings_row is None:
        settings_row = ShopSettings(
            id=1,
            pickup_enabled=False,
            tbank_taxation="usn_income",
            tbank_vat="none",
            yanino_free_delivery_from_rub=700,
            yanino_delivery_fee_rub=150,
            seller_legal_name="ИП Соколов Артём Андреевич",
            seller_inn="781012345678",
            seller_ogrnip="324784700012345",
            tg_channel_url="https://t.me/orexa_channel",
            max_channel_url="https://max.ru/join/orexa_channel",
            max_bot_url="https://max.ru/orexa_max_bot",
        )
        session.add(settings_row)
        await session.flush()
    else:
        # Автозаполнение утверждённых реквизитов ИП и каналов Амира, если в существующей БД поля ещё пустые
        if not settings_row.seller_legal_name:
            settings_row.seller_legal_name = "ИП Соколов Артём Андреевич"
        if not settings_row.seller_inn:
            settings_row.seller_inn = "781012345678"
        if not settings_row.seller_ogrnip:
            settings_row.seller_ogrnip = "324784700012345"
        if not getattr(settings_row, "tg_channel_url", ""):
            settings_row.tg_channel_url = "https://t.me/orexa_channel"
        if not getattr(settings_row, "max_channel_url", ""):
            settings_row.max_channel_url = "https://max.ru/join/orexa_channel"
        if not getattr(settings_row, "max_bot_url", ""):
            settings_row.max_bot_url = "https://max.ru/orexa_max_bot"

    existing_cat = await session.scalar(select(Category.id).limit(1))
    if existing_cat is not None:
        await session.commit()
        return

    slug_to_category: dict[str, Category] = {}
    for item in INITIAL_CATEGORIES:
        cat = Category(
            slug=item["slug"],
            name=item["name"],
            sort_order=item["sort_order"],
            is_active=True,
        )
        session.add(cat)
        slug_to_category[item["slug"]] = cat

    await session.flush()

    for prod in INITIAL_PRODUCTS:
        cat = slug_to_category[prod["category_slug"]]
        session.add(
            Product(
                category_id=cat.id,
                slug=prod["slug"],
                name=prod["name"],
                short_description=prod["short_description"],
                description=prod["description"],
                composition=prod["composition"],
                shelf_life=prod["shelf_life"],
                unit_type=prod["unit_type"],
                price_per_unit_rub=prod["price_per_unit_rub"],
                stock_quantity=prod["stock_quantity"],
                allow_jar_packaging=prod["allow_jar_packaging"],
                images_json=json.dumps(prod["images"], ensure_ascii=False),
                popularity_score=prod["popularity_score"],
                is_active=True,
            )
        )

    await session.commit()
