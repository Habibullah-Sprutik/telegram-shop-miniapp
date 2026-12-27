# Интернет-магазин для Telegram и MAX (Mini App)

[![CI](https://github.com/Habibullah-Sprutik/telegram-shop-miniapp/actions/workflows/ci.yml/badge.svg)](https://github.com/Habibullah-Sprutik/telegram-shop-miniapp/actions/workflows/ci.yml)
![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)
![aiogram 3](https://img.shields.io/badge/aiogram-3.x-2CA5E0?logo=telegram&logoColor=white)
![React 19 + TypeScript](https://img.shields.io/badge/React_19-TypeScript-3178C6?logo=typescript&logoColor=white)
![Tests](https://img.shields.io/badge/pytest-62_passed-16A34A)

Магазин весовых и штучных товаров внутри **Telegram** и **MAX** на единой базе данных: витрина Mini App, боты уведомлений и поддержки, веб-панель продавца `/admin`, эквайринг Т-Банка с чеками 54-ФЗ и генерация векторных этикеток `75×110 мм` под термопринтер.

<p align="center">
  <img src="assets/showcase/demo.gif" width="330" alt="Демонстрация витрины и оформления заказа" />
</p>

<p align="center">
  <img src="assets/showcase/01-catalog.png" width="31%" alt="Каталог товаров" />
  <img src="assets/showcase/02-product-sheet.png" width="31%" alt="Выбор веса и отзывы" />
  <img src="assets/showcase/03-cart-map.png" width="31%" alt="Корзина и карта доставки" />
</p>

### Панель продавца (`/admin`) и сборочная термоэтикетка `75×110 мм`

<table>
  <tr>
    <td width="69%" valign="middle">
      <img src="assets/showcase/04-admin-orders.png" width="100%" alt="Панель продавца — заказы и статусы" />
    </td>
    <td width="31%" valign="middle">
      <img src="assets/showcase/05-thermal-label.png" width="100%" alt="Векторная PDF-наклейка 75x110 мм" />
    </td>
  </tr>
</table>

---

## Что реализовано

- **Единая витрина для Telegram и MAX:** автоматическое определение мессенджера (`Telegram.WebApp` / `MAX Bridge`), проверка криптоподписи `initData` (`HMAC-SHA256`) на бэкенде, единый пульт продавца в Telegram.
- **Каталог и весовой учёт:** набор веса от `100 г` с шагом `+100 г` или поштучно, выбор фасовки, поиск по русским словам (`е = ё`), сезонные скидки, фото- и видеообзоры в карточке товара, проверенные отзывы покупателей с публикацией в канал.
- **Корзина, курьер и межгород до ПВЗ:**
  - локальная зона доставки с интерактивной картой (`Leaflet`), подсказками адресов и порогом бесплатной доставки;
  - отправка по РФ через ПВЗ: покупатель оставляет заявку с городом, система считает общий вес заказа и бронирует остаток, продавец вводит точную цену пересылки и одной кнопкой выставляет в бот общий счёт.
- **Эквайринг Т-Банка и 54-ФЗ:** оплата через СБП, T-Pay и карты (`/v2/Init`), сверка `SHA-256` подписи вебхуков, фискальные чеки ФФД 1.05 с по-копеечным распределением скидки при списании баллов, оформление возврата денег (`/v2/Cancel`) прямо из админки.
- **Лояльность и реферальная программа:** кэшбэк баллами, бонусы за приглашённых друзей после их первой оплаты, учёт отчислений на благотворительность, повтор прошлого заказа в один клик с проверкой текущих остатков.
- **Сборка и склад:** после оплаты продавцу в чат автоматически приходит готовый векторный PDF-стикер `75×110 мм` со списком позиций, граммовкой и чекбоксами `[ ]` (длинные заказы сами делятся на листы `1/2`, `2/2`).
- **Веб-админка `/admin` и поддержка:** вход владельца из Telegram либо с ПК с подтверждением в 1 клик через бота (показ IP и браузера), аналитика аудитории и брошенных корзин, живая поддержка клиентов из обоих мессенджеров через закрытую группу с темами (`Forum Topics`).

---

## Стек и инженерные детали

- **Backend:** `Python 3.12`, `FastAPI`, `aiogram 3.x`, `SQLAlchemy 2.0 (async)`, `SQLite (WAL)`, `ReportLab`, `Pillow`, `httpx`, `PyJWT`.
- **Frontend:** `React 19`, `TypeScript`, `Vite`, `Tailwind CSS 4`, `Leaflet`, `lucide-react` (`AdminApp` вынесен в отдельный чанк через `React.lazy`).
- **Инфраструктура:** `Docker Compose` + `Caddy` (автоматический TLS), `GitHub Actions CI`.

Несколько практических деталей (подробнее со схемой — в [`docs/ARCHITECTURE.md`](./docs/ARCHITECTURE.md)):
1. **Никаких `float` в деньгах и весе:** остатки хранятся в граммах (`int`), цены и баллы — в рублях (`int`), расчёты с Т-Банком и позициями чека 54-ФЗ — строго в копейках (`int`).
2. **Защита от гонок (race conditions):** списание последнего остатка со склада, списание баллов, подтверждение оплаты и отмена заказа выполняются атомарными `UPDATE ... WHERE` в SQL — параллельные запросы и повторные вебхуки банка не могут увести склад в минус или начислить кэшбэк дважды.
3. **Непротухающая ссылка счёта за межгород:** кнопка оплаты подписывается `HMAC` (`GET /api/orders/{num}/pay?sig=...`) и создаёт платёжную сессию `/v2/Init` в банке только в момент клика покупателя, чтобы форма оплаты не истекала за ночь.
4. **Работа в мобильных сетях РФ и на реальных термопринтерах:** SDK `telegram-web-app.js` и `max-web-app.js` раздаются локально со своего домена без блокирующих внешних CDN; для `securepay.tinkoff.ru` встроен корневой сертификат Минцифры; на этикетке `75×110 мм` убраны сплошные чёрные заливки, перегревающие термоголовку принтера.

---

## Быстрый запуск локально (демо-режим без ключей банка и ботов)

В режиме `APP_ENV=development` витрина, корзина, демо-оплата, генерация PDF-этикеток `75×110 мм` и админка `/admin` работают сразу из коробки.

```bash
# 1. Бэкенд (API + стартовый каталог с фото на http://127.0.0.1:8000)
cd backend
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
PYTHONPATH=. uvicorn app.main:app --reload --port 8000
```

```bash
# 2. Фронтенд во втором терминале (витрина http://127.0.0.1:5173 и админка http://127.0.0.1:5173/admin)
cd frontend
npm install
npm run dev
```

Прогон всех автотестов (каталог, расчёты корзины и чеков 54-ФЗ, гонки остатков, возвраты Т-Банка, `2FA`, MAX и права доступа):

```bash
cd backend
PYTHONPATH=. pytest -v
```

---

## Продакшен-деплой (Docker + Caddy HTTPS)

```bash
cp backend/.env.example backend/.env
# Заполнить BOT_TOKEN, ADMIN_TG_IDS, ADMIN_PASSWORD (12+ симв.), JWT_SECRET_KEY (32+ симв.),
# WEBAPP_PUBLIC_URL=https://ваш-домен.ru и ключи Т-Банка / MAX
cd deploy
DOMAIN=ваш-домен.ru docker compose up -d --build
```

## Лицензия

[MIT](./LICENSE)
