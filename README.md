# Магазин в Telegram и MAX (Mini App)

**Русский** · [English](./README.en.md)

[![CI](https://github.com/Habibullah-Sprutik/telegram-shop-miniapp/actions/workflows/ci.yml/badge.svg)](https://github.com/Habibullah-Sprutik/telegram-shop-miniapp/actions/workflows/ci.yml)
![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)
![aiogram 3](https://img.shields.io/badge/aiogram-3.x-2CA5E0?logo=telegram&logoColor=white)
![React + TypeScript](https://img.shields.io/badge/React-TypeScript-3178C6?logo=typescript&logoColor=white)
![Tests](https://img.shields.io/badge/tests-62_passed-16A34A)

Интернет-магазин продуктов на развес и поштучно. Работает как мини-приложение сразу в **Telegram** и **MAX** на общей базе данных — с онлайн-оплатой через Т-Банк, веб-админкой продавца и печатью сборочных наклеек `75×110 мм` на термопринтер.

<p align="center">
  <img src="assets/showcase/demo.gif" width="24%" alt="Демо оформления заказа" />
  <img src="assets/showcase/01-catalog.png" width="24%" alt="Каталог" />
  <img src="assets/showcase/02-product-sheet.png" width="24%" alt="Карточка товара" />
  <img src="assets/showcase/03-cart-map.png" width="24%" alt="Корзина и карта" />
</p>

<table>
  <tr>
    <td width="69%" valign="middle">
      <img src="assets/showcase/04-admin-orders.png" width="100%" alt="Веб-админка продавца" />
    </td>
    <td width="31%" valign="middle">
      <img src="assets/showcase/05-thermal-label.png" width="100%" alt="Термоэтикетка 75x110 мм" />
    </td>
  </tr>
</table>

## Что внутри

- **Два мессенджера, один пульт:** покупатели заходят из Telegram или MAX, а все заказы, оплаты и вопросы поддержки приходят продавцу в один Telegram-бот и админку `/admin`.
- **Удобный выбор веса:** набор от `100 г` с шагом `+100 г` или поштучно, выбор упаковки, скидки, поиск с учётом `е/ё`, фото и видео в карточках, отзывы только после реальной покупки.
- **Курьер и отправка по России:** выбор дома на карте для местной доставки; для других городов продавец узнаёт цену пересылки до ПВЗ и одной кнопкой выставляет в бот общий счёт.
- **Оплата и чеки:** Т-Банк (СБП, T-Pay, карты), автоматические чеки по 54-ФЗ и возврат денег покупателю прямо из админки.
- **Баллы и повтор заказа:** кэшбэк баллами, бонусы за приглашённых друзей, повтор прошлого заказа в один клик и отчисление процента с покупок на благотворительность.
- **Готовая наклейка на коробку:** после оплаты бот сам присылает PDF-этикетку `75×110 мм` под термопринтер со списком товаров и пустыми квадратиками для сборщика.

## Стек и важные мелочи

- **Бэкенд:** `Python 3.12`, `FastAPI`, `aiogram 3`, `SQLAlchemy 2.0 (async)`, `SQLite (WAL)`, `ReportLab`, `Pillow`.
- **Фронтенд:** `React 19`, `TypeScript`, `Vite`, `Tailwind CSS`, `Leaflet` (код админки грузится отдельно и не утяжеляет витрину).
- **Деплой:** `Docker Compose` + `Caddy` (автоматический HTTPS), `GitHub Actions`.

Что продумано в коде (подробнее со схемой — в [`docs/ARCHITECTURE.md`](./docs/ARCHITECTURE.md)):
- Деньги и вес хранятся только в целых числах (рубли/копейки и граммы), без `float` и ошибок округления в чеках.
- Остатки на складе и бонусы защищены от двойных нажатий: два человека не купят последний товар одновременно, а повторный сигнал от банка не начислит баллы дважды.
- Ссылка на оплату межгорода не протухает за ночь — сессия в банке создаётся в тот момент, когда покупатель нажимает кнопку «Оплатить».
- Вход в `/admin` с браузера подтверждается в один клик через Telegram владельца (с показом IP и устройства), а ключевые сценарии проверены автотестами (`62 passed`).

## Запуск локально

Демо-режим работает сразу без токенов ботов и без ключей банка — можно пощёлкать витрину, оформить демо-оплату, зайти в `/admin` и скачать PDF-наклейку.

```bash
# 1. Бэкенд (http://127.0.0.1:8000)
cd backend
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
PYTHONPATH=. uvicorn app.main:app --reload --port 8000
```

```bash
# 2. Фронтенд во втором окне (http://127.0.0.1:5173 и http://127.0.0.1:5173/admin)
cd frontend
npm install
npm run dev
```

```bash
# Автотесты
cd backend && PYTHONPATH=. pytest -v
```

### Запуск на сервере (Docker + Caddy)

```bash
cp backend/.env.example backend/.env
# Заполнить BOT_TOKEN, ADMIN_TG_IDS, ADMIN_PASSWORD, JWT_SECRET_KEY и WEBAPP_PUBLIC_URL
cd deploy && DOMAIN=shop.example.ru docker compose up -d --build
```

## Лицензия

[MIT](./LICENSE)
