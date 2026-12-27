# Этап 1: Сборка фронтенда (Витрина + Веб-админка с code-splitting)
FROM node:22-alpine AS frontend-build
WORKDIR /build/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

# Этап 2: Единый Python-сервер (FastAPI + aiogram 3 + ReportLab PDF 75x110 + статика SPA)
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app
COPY backend/requirements.txt ./backend/requirements.txt
RUN pip install --no-cache-dir -r ./backend/requirements.txt

COPY assets/brand ./assets/brand
COPY assets/products ./assets/products
COPY backend ./backend
COPY --from=frontend-build /build/frontend/dist ./frontend/dist

WORKDIR /app/backend
EXPOSE 8000
# forwarded-allow-ips: за Caddy видим реальный IP посетителя (иначе защита входа от подбора пароля блокирует всех сразу)
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips", "*"]
