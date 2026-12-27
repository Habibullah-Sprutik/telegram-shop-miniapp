import hashlib
import hmac
from pathlib import Path
import re
import ssl
from typing import Any

import certifi
import httpx

from app.config import settings
from app.models import Order, ShopSettings
from app.services.label_pdf import format_packaging_ru, format_quantity_ru

TBANK_INIT_URL = "https://securepay.tinkoff.ru/v2/Init"
TBANK_CANCEL_URL = "https://securepay.tinkoff.ru/v2/Cancel"

_TBANK_SSL_CTX: ssl.SSLContext | None = None


def get_russian_ca_ssl_context() -> ssl.SSLContext:
    """
    Шлюзы Т-Банка (securepay.tinkoff.ru) и MAX API (platform-api2.max.ru) могут использовать
    сертификат НУЦ Минцифры РФ (Russian Trusted Root CA). Подгружаем его поверх certifi,
    сохраняя полную криптографическую проверку TLS и домена.
    """
    global _TBANK_SSL_CTX
    if _TBANK_SSL_CTX is not None:
        return _TBANK_SSL_CTX

    ctx = ssl.create_default_context(cafile=certifi.where())
    ru_ca_file = Path(__file__).resolve().parent.parent / "assets" / "certs" / "russian_trusted_ca.pem"
    if ru_ca_file.is_file():
        ctx.load_verify_locations(cafile=str(ru_ca_file))
    _TBANK_SSL_CTX = ctx
    return ctx


_get_tbank_ssl_context = get_russian_ca_ssl_context


def compute_tbank_token(payload: dict[str, Any], secret_key: str) -> str:
    """
    Формирование подписи Token по официальному алгоритму интернет-эквайринга Т-Банка:
    1. Берём все корневые параметры (исключая Token и вложенные словари/списки вроде Receipt, DATA).
    2. Добавляем Password = secret_key.
    3. Сортируем по ключу по алфавиту, конкатенируем значения (bool в 'true'/'false') и считаем SHA-256.
    """
    flat: dict[str, str] = {}
    for key, val in payload.items():
        if key == "Token" or val is None or isinstance(val, (dict, list)):
            continue
        if isinstance(val, bool):
            flat[key] = "true" if val else "false"
        else:
            flat[key] = str(val)

    flat["Password"] = secret_key
    concatenated = "".join(flat[k] for k in sorted(flat.keys()))
    return hashlib.sha256(concatenated.encode("utf-8")).hexdigest()


def verify_tbank_webhook_token(payload: dict[str, Any], secret_key: str | None = None) -> bool:
    secret = (secret_key if secret_key is not None else settings.tbank_secret_key).strip()
    received_token = str(payload.get("Token") or "")
    if not secret or not received_token:
        return False
    expected = compute_tbank_token(payload, secret)
    return hmac.compare_digest(expected, received_token)


def normalize_phone_for_receipt(raw_phone: str) -> str:
    digits = re.sub(r"\D+", "", raw_phone or "")
    if len(digits) == 11 and digits.startswith("8"):
        digits = "7" + digits[1:]
    elif len(digits) == 10:
        digits = "7" + digits
    return f"+{digits}" if digits else "+70000000000"


def build_tbank_receipt(order: Order, shop_cfg: ShopSettings) -> dict[str, Any]:
    """
    Формирует фискальный чек по 54-ФЗ (ФФД 1.05) для онлайн-кассы ИП в Т-Банке.
    Скидка баллами распределяется пропорционально в целых копейках так,
    чтобы сумма всех позиций чека (Items.Amount) копейка в копейку совпадала с итоговой суммой платежа.
    """
    target_total_kopecks = int(order.total_payable_rub) * 100
    tax = shop_cfg.tbank_vat or "none"
    taxation = shop_cfg.tbank_taxation or "usn_income"

    raw_lines: list[dict[str, Any]] = []
    for it in order.items:
        qty_str = format_quantity_ru(it)
        pkg_str = format_packaging_ru(it)
        title = f"{it.product_name_snapshot} ({qty_str}, {pkg_str})"[:128]
        raw_lines.append(
            {
                "name": title,
                "base_kopecks": int(it.line_total_rub) * 100,
                "payment_object": "commodity",
            }
        )

    if order.delivery_fee_rub > 0:
        delivery_title = "Доставка Ozon" if order.delivery_method == "ozon_russia" else "Доставка заказа"
        raw_lines.append(
            {
                "name": delivery_title,
                "base_kopecks": int(order.delivery_fee_rub) * 100,
                "payment_object": "service",
            }
        )

    gross_kopecks = sum(line["base_kopecks"] for line in raw_lines)
    if gross_kopecks <= 0 or not raw_lines:
        raise ValueError("Пустой состав заказа для фискального чека")

    # Распределяем итоговую сумму к оплате пропорционально между строками (каждая строка >= 1 копейки)
    allocated: list[int] = []
    running_sum = 0
    for idx, line in enumerate(raw_lines):
        if idx < len(raw_lines) - 1:
            share = max(1, (line["base_kopecks"] * target_total_kopecks) // gross_kopecks)
            allocated.append(share)
            running_sum += share
        else:
            remainder = target_total_kopecks - running_sum
            allocated.append(remainder)

    # На случай если из-за округления последняя строка стала <= 0, переносим по копейке с самых крупных строк
    while allocated[-1] <= 0:
        max_idx = max(range(len(allocated) - 1), key=lambda i: allocated[i])
        if allocated[max_idx] <= 1:
            raise ValueError("Сумма к оплате слишком мала для распределения по позициям чека 54-ФЗ")
        allocated[max_idx] -= 1
        allocated[-1] += 1

    receipt_items: list[dict[str, Any]] = []
    for line, amt_kopecks in zip(raw_lines, allocated, strict=True):
        # Quantity = 1 (фасованная позиция) гарантирует точное равенство Price * Quantity == Amount без дробных копеек
        receipt_items.append(
            {
                "Name": line["name"],
                "Price": amt_kopecks,
                "Quantity": 1,
                "Amount": amt_kopecks,
                "PaymentMethod": "full_payment",
                "PaymentObject": line["payment_object"],
                "Tax": tax,
            }
        )

    return {
        "Phone": normalize_phone_for_receipt(order.customer_phone),
        "Taxation": taxation,
        "Items": receipt_items,
    }


async def init_tbank_payment(
    *,
    order_number: str,
    amount_rub: int,
    description: str,
    public_base_url: str,
    receipt: dict[str, Any] | None = None,
    terminal_key: str | None = None,
    secret_key: str | None = None,
) -> dict[str, str]:
    """
    Создаёт платёжную сессию в Т-Банке (/v2/Init).
    Сумма строго переводится в целые копейки (amount_rub * 100).
    Если в настройках включена фискализация 54-ФЗ (receipt), передаёт Receipt для пробития чека ИП.
    """
    t_key = (terminal_key if terminal_key is not None else settings.tbank_terminal_key).strip()
    s_key = (secret_key if secret_key is not None else settings.tbank_secret_key).strip()
    if not t_key or not s_key:
        raise RuntimeError("Ключи Т-Банка (TBANK_TERMINAL_KEY / TBANK_SECRET_KEY) не заданы в .env")

    amount_kopecks = int(amount_rub) * 100
    if amount_kopecks < 1000:
        raise ValueError("Минимальная сумма платежа Т-Банк / СБП составляет 10 ₽ (1000 копеек)")

    base = public_base_url.rstrip("/")
    base_order_number = re.sub(r"-R[0-9_]+$", "", order_number)
    req_body: dict[str, Any] = {
        "TerminalKey": t_key,
        "Amount": amount_kopecks,
        "OrderId": order_number,
        "Description": description[:140],
        "NotificationURL": f"{base}/api/payments/tbank/webhook",
        "SuccessURL": f"{base}/api/orders/{base_order_number}/payment-return?result=success",
        "FailURL": f"{base}/api/orders/{base_order_number}/payment-return?result=fail",
    }
    if receipt is not None:
        req_body["Receipt"] = receipt

    req_body["Token"] = compute_tbank_token(req_body, s_key)

    async with httpx.AsyncClient(timeout=15.0, verify=_get_tbank_ssl_context(), trust_env=False) as client:
        resp = await client.post(TBANK_INIT_URL, json=req_body)
        resp.raise_for_status()
        data = resp.json()

    if not data.get("Success"):
        msg = data.get("Message") or data.get("Details") or "Ошибка инициализации платежа Т-Банк"
        raise RuntimeError(str(msg))

    return {
        "payment_id": str(data["PaymentId"]),
        "payment_url": str(data["PaymentURL"]),
    }


async def cancel_tbank_payment(
    *,
    payment_id: str,
    receipt: dict[str, Any] | None = None,
    terminal_key: str | None = None,
    secret_key: str | None = None,
) -> dict[str, Any]:
    """
    Автоматический возврат / отмена платежа в Т-Банке (/v2/Cancel).
    Если включена фискализация 54-ФЗ, передаёт чек возврата прихода (Receipt).
    """
    t_key = (terminal_key if terminal_key is not None else settings.tbank_terminal_key).strip()
    s_key = (secret_key if secret_key is not None else settings.tbank_secret_key).strip()
    if not t_key or not s_key:
        raise RuntimeError("Ключи Т-Банка не заданы в .env")

    req_body: dict[str, Any] = {
        "TerminalKey": t_key,
        "PaymentId": str(payment_id),
    }
    if receipt is not None:
        req_body["Receipt"] = receipt
    req_body["Token"] = compute_tbank_token(req_body, s_key)

    async with httpx.AsyncClient(timeout=15.0, verify=_get_tbank_ssl_context(), trust_env=False) as client:
        resp = await client.post(TBANK_CANCEL_URL, json=req_body)
        resp.raise_for_status()
        data = resp.json()

    if not data.get("Success"):
        msg = data.get("Message") or data.get("Details") or "Ошибка возврата платежа в Т-Банке"
        raise RuntimeError(str(msg))

    return {
        "status": str(data.get("Status") or ""),
        "original_amount": data.get("OriginalAmount"),
        "new_amount": data.get("NewAmount"),
    }
