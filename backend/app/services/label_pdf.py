from datetime import timezone
from io import BytesIO
from pathlib import Path
import re
from zoneinfo import ZoneInfo

from reportlab.lib import colors
from reportlab.lib.units import mm
from reportlab.lib.utils import simpleSplit
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas

from app.models import Order, OrderItem

LABEL_WIDTH = 75 * mm
LABEL_HEIGHT = 110 * mm
MARGIN_X = 4 * mm
MARGIN_TOP = 4 * mm
CONTENT_WIDTH = LABEL_WIDTH - 2 * MARGIN_X

# Правая колонка под вес и тару (чтобы всё стояло строго по линейке и не слипалось с названием)
RIGHT_COL_W = 22.5 * mm
CHECKBOX_SIZE = 3.5 * mm
NAME_COL_X = MARGIN_X + CHECKBOX_SIZE + 1.8 * mm
NAME_COL_MAX_W = CONTENT_WIDTH - CHECKBOX_SIZE - 1.8 * mm - RIGHT_COL_W - 1.5 * mm

FONT_REGULAR = "OrexaDejaVu"
FONT_BOLD = "OrexaDejaVuBold"
_FONTS_REGISTERED = False

MSK_TZ = ZoneInfo("Europe/Moscow")


def _ensure_fonts_registered() -> None:
    global _FONTS_REGISTERED
    if _FONTS_REGISTERED:
        return
    fonts_dir = Path(__file__).resolve().parent.parent / "assets" / "fonts"
    reg_path = fonts_dir / "DejaVuSans.ttf"
    bold_path = fonts_dir / "DejaVuSans-Bold.ttf"
    if not reg_path.exists() or not bold_path.exists():
        raise RuntimeError(f"Кириллические шрифты для PDF не найдены в {fonts_dir}")
    pdfmetrics.registerFont(TTFont(FONT_REGULAR, str(reg_path)))
    pdfmetrics.registerFont(TTFont(FONT_BOLD, str(bold_path)))
    _FONTS_REGISTERED = True


def calc_item_weight_grams(item: OrderItem) -> int:
    """Точный расчёт веса позиции в граммах (для весов и заявки Ozon Доставки)."""
    if item.unit_type == "weight":
        return int(item.quantity)
    # Для штучных позиций пытаемся прочитать вес из названия, например «(стекло 350 г)» или «0.5 кг»
    name = (item.product_name_snapshot or "").lower()
    m_g = re.search(r"(\d+)\s*г\b", name)
    if m_g:
        return int(m_g.group(1)) * int(item.quantity)
    m_kg = re.search(r"(\d+(?:[.,]\d+)?)\s*кг\b", name)
    if m_kg:
        kg_str = m_kg.group(1).replace(",", ".")
        try:
            grams_each = int(round(float(kg_str) * 1000))
            return grams_each * int(item.quantity)
        except ValueError:
            pass
    return 400 * int(item.quantity)


def calc_order_total_weight_grams(items: list[OrderItem]) -> int:
    return sum(calc_item_weight_grams(it) for it in items)


def format_weight_total_ru(grams: int) -> str:
    if grams <= 0:
        return "0 г"
    if grams >= 1000 and grams % 1000 == 0:
        return f"{grams // 1000} кг ({grams} г)"
    if grams >= 1000:
        kg_whole = grams // 1000
        rem_hundreds = (grams % 1000) // 100
        if (grams % 100) == 0 and rem_hundreds > 0:
            return f"{kg_whole},{rem_hundreds} кг ({grams} г)"
    return f"{grams} г"


def format_weight_short_ru(grams: int) -> str:
    """Короткий вес для подвала этикетки: «850 г», «1,9 кг», «2 кг»."""
    if grams < 1000:
        return f"{max(grams, 0)} г"
    whole, rest = divmod(grams, 1000)
    if rest == 0:
        return f"{whole} кг"
    tenths = (rest + 50) // 100
    if tenths >= 10:
        return f"{whole + 1} кг"
    return f"{whole},{tenths} кг"


def format_quantity_ru(item: OrderItem) -> str:
    if item.unit_type == "weight":
        if item.quantity >= 1000 and item.quantity % 1000 == 0:
            return f"{item.quantity // 1000} кг ({item.quantity} г)"
        return f"{item.quantity} г"
    return f"{item.quantity} шт."


def _format_quantity_short_ru(item: OrderItem) -> str:
    if item.unit_type == "weight":
        if item.quantity >= 1000 and item.quantity % 1000 == 0:
            return f"{item.quantity // 1000} кг"
        return f"{item.quantity} г"
    return f"{item.quantity} шт."


def format_packaging_ru(item: OrderItem) -> str:
    if item.packaging_type == "jar_500g":
        jars = max(1, (item.quantity + 499) // 500) if item.unit_type == "weight" else item.quantity
        return f"{jars}× Банка 500 г" if jars > 1 else "Банка 500 г"
    if item.packaging_type == "jar_1kg":
        jars = max(1, (item.quantity + 999) // 1000) if item.unit_type == "weight" else item.quantity
        return f"{jars}× Банка 1 кг" if jars > 1 else "Банка 1 кг"
    return "Пакет"


def _measure_item_height_pt(idx: int, item: OrderItem) -> float:
    name_lines = simpleSplit(f"{idx}. {item.product_name_snapshot}", FONT_BOLD, 7.3, NAME_COL_MAX_W)
    # Минимум 2 строки высоты (под правую колонку «вес + тара»), чтобы ничего не наезжало
    eff_lines = max(2, len(name_lines))
    return (eff_lines * 3.05 * mm) + (2.0 * mm)


def _clip_lines(lines: list[str], limit: int) -> list[str]:
    """Если текст не влез в отведённые строки, ставим «…», чтобы сборщик понимал: смотреть полный адрес в заказе."""
    if len(lines) <= limit:
        return lines
    clipped = lines[:limit]
    clipped[-1] = clipped[-1].rstrip()[:-1] + "…" if clipped[-1].rstrip() else "…"
    return clipped


def generate_order_label_pdf(order: Order) -> bytes:
    """
    Генерирует чистую векторную PDF-термоэтикетку ровно 75×110 мм без сплошных чёрных заливок
    (чтобы термоголовка принтера не перегревалась, не полосила и не жевала ленту).
    Если позиций много — автоматически разбивает сборку на стикеры 1/N, 2/N без обрезки.
    """
    _ensure_fonts_registered()

    items = list(order.items)
    total_grams = calc_order_total_weight_grams(items)
    created_at = order.created_at if order.created_at.tzinfo else order.created_at.replace(tzinfo=timezone.utc)
    date_str = created_at.astimezone(MSK_TZ).strftime("%d.%m.%Y %H:%M")

    is_ozon = order.delivery_method == "ozon_russia"
    is_pickup = order.delivery_method == "pickup_yanino"
    badge_text = "OZON ДОСТАВКА" if is_ozon else ("САМОВЫВОЗ" if is_pickup else "ЯНИНО-1")

    raw_addr = order.delivery_address.strip()
    if is_ozon:
        addr_prefix = f"Город / ПВЗ: {raw_addr or 'Ozon Доставка по РФ'}"
    elif is_pickup:
        addr_prefix = f"Самовывоз: {raw_addr or 'Янино-1'}"
    else:
        addr_prefix = f"Адрес: {raw_addr or 'Доставка по Янино-1'}"

    addr_lines = _clip_lines(simpleSplit(addr_prefix, FONT_REGULAR, 7.1, CONTENT_WIDTH), 3)
    comment_lines = (
        _clip_lines(simpleSplit(f"Прим.: {order.comment.strip()}", FONT_REGULAR, 6.7, CONTENT_WIDTH), 2)
        if order.comment and order.comment.strip()
        else []
    )
    customer_lines = _clip_lines(
        simpleSplit(f"{order.customer_name}  ·  {order.customer_phone}", FONT_BOLD, 8.0, CONTENT_WIDTH), 2
    )

    ozon_memo_h = (7.0 * mm) if is_ozon else 0.0
    table_head_h = 4.6 * mm

    # Точный расчёт доступной высоты под строки таблицы на 1-м и следующих листах
    header_h_first = (
        MARGIN_TOP
        + (10.2 * mm)
        + (len(customer_lines) * 3.3 * mm)
        + (len(addr_lines) * 3.0 * mm)
        + (len(comment_lines) * 2.8 * mm)
        + ozon_memo_h
        + (2.4 * mm)
        + table_head_h
    )
    header_h_cont = MARGIN_TOP + (10.2 * mm) + (4.5 * mm) + table_head_h
    footer_h = 11.2 * mm

    avail_first = LABEL_HEIGHT - header_h_first - footer_h
    avail_cont = LABEL_HEIGHT - header_h_cont - footer_h

    pages: list[list[tuple[int, OrderItem]]] = []
    current_page: list[tuple[int, OrderItem]] = []
    used_h = 0.0
    limit_h = avail_first

    for idx, item in enumerate(items, start=1):
        item_h = _measure_item_height_pt(idx, item)
        if current_page and (used_h + item_h) > limit_h:
            pages.append(current_page)
            current_page = [(idx, item)]
            used_h = item_h
            limit_h = avail_cont
        else:
            current_page.append((idx, item))
            used_h += item_h

    if current_page or not pages:
        pages.append(current_page)

    total_pages = len(pages)
    buf = BytesIO()
    c = canvas.Canvas(buf, pagesize=(LABEL_WIDTH, LABEL_HEIGHT))
    c.setTitle(f"OREXA Sticker {order.order_number}")

    right_edge = LABEL_WIDTH - MARGIN_X

    for page_idx, page_items in enumerate(pages, start=1):
        c.setFillColor(colors.black)
        c.setStrokeColor(colors.black)

        # 1. Чистая контрастная шапка на белом фоне (без перегрева термоголовки!)
        top_y = LABEL_HEIGHT - MARGIN_TOP
        c.setFont(FONT_BOLD, 6.8)
        c.drawString(MARGIN_X, top_y - 2.3 * mm, "OREXA · ЛИСТ СБОРКИ")

        c.setFont(FONT_BOLD, 13.0)
        c.drawString(MARGIN_X, top_y - 7.3 * mm, f"#{order.order_number}")

        # Рамка типа доставки справа сверху (белый фон, чёткая чёрная обводка)
        c.setFont(FONT_BOLD, 6.8)
        badge_w = pdfmetrics.stringWidth(badge_text, FONT_BOLD, 6.8) + 3.6 * mm
        badge_h = 4.4 * mm
        badge_x = right_edge - badge_w
        badge_y = top_y - badge_h - 0.3 * mm
        c.setLineWidth(0.9)
        c.roundRect(badge_x, badge_y, badge_w, badge_h, 1.0 * mm, stroke=1, fill=0)
        c.drawCentredString(badge_x + badge_w / 2.0, badge_y + 1.35 * mm, badge_text)

        c.setFont(FONT_REGULAR, 6.2)
        c.drawRightString(right_edge, top_y - 7.5 * mm, f"{date_str}  ·  {page_idx}/{total_pages}")

        divider_top_y = top_y - 9.4 * mm
        c.setLineWidth(0.9)
        c.line(MARGIN_X, divider_top_y, right_edge, divider_top_y)

        y = divider_top_y - 3.4 * mm

        # 2. Получатель и адрес (на 1-м листе полностью, на следующих — краткая шапка)
        if page_idx == 1:
            c.setFont(FONT_BOLD, 8.0)
            for cl in customer_lines:
                c.drawString(MARGIN_X, y, cl)
                y -= 3.3 * mm

            c.setFont(FONT_REGULAR, 7.1)
            for al in addr_lines:
                c.drawString(MARGIN_X, y, al)
                y -= 3.0 * mm

            if comment_lines:
                c.setFont(FONT_REGULAR, 6.7)
                for cml in comment_lines:
                    c.drawString(MARGIN_X, y, cml)
                    y -= 2.8 * mm

            if is_ozon:
                memo_box_h = 4.4 * mm
                memo_y = y + 0.4 * mm - memo_box_h
                c.setLineWidth(0.75)
                c.roundRect(MARGIN_X, memo_y, CONTENT_WIDTH, memo_box_h, 0.9 * mm, stroke=1, fill=0)
                c.setFont(FONT_BOLD, 6.3)
                c.drawCentredString(
                    LABEL_WIDTH / 2.0,
                    memo_y + 1.4 * mm,
                    "НЕ ЗАКЛЕИВАТЬ коробку до осмотра в ПВЗ Ozon",
                )
                y = memo_y - 2.6 * mm
            else:
                y -= 0.7 * mm
        else:
            c.setFont(FONT_REGULAR, 7.0)
            c.drawString(MARGIN_X, y, f"Продолжение заказа #{order.order_number} ({order.customer_phone})")
            y -= 2.8 * mm

        # 3. Заголовок таблицы позиций
        c.setLineWidth(0.65)
        c.line(MARGIN_X, y + 1.2 * mm, right_edge, y + 1.2 * mm)
        c.setFont(FONT_BOLD, 6.1)
        c.drawString(MARGIN_X + 0.7 * mm, y - 1.6 * mm, "✓")
        c.drawString(NAME_COL_X, y - 1.6 * mm, "ПОЗИЦИЯ")
        c.drawRightString(right_edge, y - 1.6 * mm, "ВЕС · ФАСОВКА")
        c.line(MARGIN_X, y - 2.7 * mm, right_edge, y - 2.7 * mm)
        y -= 5.6 * mm

        # 4. Строки позиций с ровно выставленными чекбоксами и колонкой веса/фасовки
        for idx, item in page_items:
            row_top_baseline = y
            # Квадратик чекбокса выровнен по первой строке названия
            c.setLineWidth(0.85)
            c.rect(
                MARGIN_X,
                row_top_baseline - CHECKBOX_SIZE + 2.45 * mm,
                CHECKBOX_SIZE,
                CHECKBOX_SIZE,
                stroke=1,
                fill=0,
            )

            name_lines = simpleSplit(f"{idx}. {item.product_name_snapshot}", FONT_BOLD, 7.3, NAME_COL_MAX_W)
            c.setFont(FONT_BOLD, 7.3)
            cur_name_y = row_top_baseline
            for nl in name_lines:
                c.drawString(NAME_COL_X, cur_name_y, nl)
                cur_name_y -= 3.05 * mm

            # Правая колонка: сверху крупно вес/шт., под ним фасовка (Банка выделяется жирно в скобках)
            qty_short = _format_quantity_short_ru(item)
            pkg_str = format_packaging_ru(item)
            is_jar = item.packaging_type in ("jar_500g", "jar_1kg")

            c.setFont(FONT_BOLD, 7.5)
            c.drawRightString(right_edge, row_top_baseline, qty_short)

            if is_jar:
                c.setFont(FONT_BOLD, 6.5)
                c.drawRightString(right_edge, row_top_baseline - 3.05 * mm, f"[{pkg_str}]")
            else:
                c.setFont(FONT_REGULAR, 6.5)
                c.drawRightString(right_edge, row_top_baseline - 3.05 * mm, pkg_str)

            eff_lines = max(2, len(name_lines))
            row_bottom_y = row_top_baseline - (eff_lines * 3.05 * mm) + 1.2 * mm
            c.setLineWidth(0.3)
            c.line(MARGIN_X, row_bottom_y, right_edge, row_bottom_y)
            y = row_bottom_y - 2.9 * mm

        # 5. Аккуратный подвал с общим весом нетто и статусом оплаты
        footer_line_y = 10.2 * mm
        c.setLineWidth(0.85)
        c.line(MARGIN_X, footer_line_y, right_edge, footer_line_y)

        if order.payment_status == "paid":
            pay_badge = f"ОПЛАЧЕНО · {order.total_payable_rub} ₽"
        elif order.payment_status == "awaiting_delivery_quote":
            pay_badge = "ЖДЁТ РАСЧЁТА OZON"
        else:
            pay_badge = f"НЕ ОПЛАЧЕНО · {order.total_payable_rub} ₽"

        c.setFont(FONT_BOLD, 7.0)
        c.drawString(MARGIN_X, 6.4 * mm, f"Позиций: {len(items)}  ·  Вес: {format_weight_short_ru(total_grams)}")
        c.drawRightString(right_edge, 6.4 * mm, pay_badge)

        c.setFont(FONT_REGULAR, 5.7)
        c.drawString(MARGIN_X, 3.4 * mm, "Сверьте вес и тару каждой позиции перед упаковкой заказа")

        c.showPage()

    c.save()
    return buf.getvalue()
