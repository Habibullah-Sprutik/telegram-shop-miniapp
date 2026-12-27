# Telegram & MAX Mini App Store

[Русский](./README.md) · **English**

[![CI](https://github.com/Habibullah-Sprutik/telegram-shop-miniapp/actions/workflows/ci.yml/badge.svg)](https://github.com/Habibullah-Sprutik/telegram-shop-miniapp/actions/workflows/ci.yml)
![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)
![aiogram 3](https://img.shields.io/badge/aiogram-3.x-2CA5E0?logo=telegram&logoColor=white)
![React + TypeScript](https://img.shields.io/badge/React-TypeScript-3178C6?logo=typescript&logoColor=white)
![Tests](https://img.shields.io/badge/tests-62_passed-16A34A)

Full-stack e-commerce store for weight-based and unit goods. Runs as a Mini App inside both **Telegram** and **MAX** on a shared database, featuring online payments, a seller web dashboard, customer support topics, and automatic `75×110 mm` thermal shipping labels.

<p align="center">
  <img src="assets/showcase/demo.gif" width="24%" alt="Live checkout flow" />
  <img src="assets/showcase/01-catalog.png" width="24%" alt="Product catalog" />
  <img src="assets/showcase/02-product-sheet.png" width="24%" alt="Weight selector & reviews" />
  <img src="assets/showcase/03-cart-map.png" width="24%" alt="Cart & delivery map" />
</p>

<table>
  <tr>
    <td width="69%" valign="middle">
      <img src="assets/showcase/04-admin-orders.png" width="100%" alt="Seller Web Admin" />
    </td>
    <td width="31%" valign="middle">
      <img src="assets/showcase/05-thermal-label.png" width="100%" alt="75x110 mm PDF thermal label" />
    </td>
  </tr>
</table>

## Features

- **Two messengers, one seller inbox:** buyers shop from Telegram or MAX, while all orders, payment alerts, and support threads land in a single Telegram workspace and `/admin` web panel.
- **Weight & unit catalog:** `100 g` step selector, packaging options, discounts, photo/video galleries, and verified post-purchase reviews.
- **Local courier & intercity shipping:** interactive `Leaflet` map for local delivery; two-step shipping quote flow for intercity pickup points with a single combined payment link.
- **Payments & instant refunds:** T-Bank acquiring (SBP QR, cards, T-Pay), fiscal receipts (54-FZ), and one-click refunds straight from `/admin`.
- **Loyalty & referrals:** bonus points cashback, friend referral rewards, one-tap order repeat with live stock validation, and transparent charity contributions.
- **Warehouse-ready labels:** once paid, the bot sends a vector `75×110 mm` PDF sticker formatted for thermal printers with item weights and packing checkboxes.

## Tech Stack & Under the Hood

- **Backend:** `Python 3.12`, `FastAPI`, `aiogram 3`, `SQLAlchemy 2.0 (async)`, `SQLite (WAL)`, `ReportLab`, `Pillow`.
- **Frontend:** `React 19`, `TypeScript`, `Vite`, `Tailwind CSS`, `Leaflet` (`/admin` is code-split via `React.lazy`).
- **Deployment:** `Docker Compose` + `Caddy` (automatic HTTPS), `GitHub Actions CI`.

Key implementation details:
- **Integer-only money and weights:** grams, rubles, and kopecks are stored and calculated strictly as integers (`int`) with zero floating-point drift.
- **Race-safe stock & bonus updates:** atomic SQL `UPDATE ... WHERE` guards prevent overselling the last item or double-crediting bonuses on duplicate payment webhooks.
- **On-click payment sessions:** intercity invoice links are `HMAC`-signed and initialize the bank session only when the buyer taps "Pay", so links never expire overnight.
- **1-click Telegram 2FA for `/admin`:** browser logins trigger an approval prompt in the owner's Telegram bot showing IP and device info. Covered by `62` integration tests.

## Quick Start (Local Demo Mode)

Demo mode works out of the box without bot tokens or bank credentials — browse the catalog, complete a demo payment, inspect `/admin`, and download `75×110 mm` PDF stickers.

```bash
# 1. Backend (http://127.0.0.1:8000)
cd backend
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
PYTHONPATH=. uvicorn app.main:app --reload --port 8000
```

```bash
# 2. Frontend in a second terminal (http://127.0.0.1:5173 and http://127.0.0.1:5173/admin)
cd frontend
npm install
npm run dev
```

```bash
# Run test suite
cd backend && PYTHONPATH=. pytest -v
```

### Production Deploy (Docker + Caddy)

```bash
cp backend/.env.example backend/.env
# Set BOT_TOKEN, ADMIN_TG_IDS, ADMIN_PASSWORD, JWT_SECRET_KEY, and WEBAPP_PUBLIC_URL
cd deploy && DOMAIN=shop.example.ru docker compose up -d --build
```

## License

[MIT](./LICENSE)
