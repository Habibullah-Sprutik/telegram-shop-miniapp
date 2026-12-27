#!/usr/bin/env bash
set -euo pipefail

# Утилита быстрого обслуживания боевого сервера OREXA (без потери данных)
PROJECT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
COMPOSE_DIR="${PROJECT_DIR}/deploy"
DB_FILE="${PROJECT_DIR}/backend/data/orexa.db"

cmd="${1:-status}"

case "$cmd" in
  status)
    echo "=== Контейнеры ==="
    docker ps --filter "name=orexa"
    echo ""
    echo "=== Проверка API ==="
    curl -fsS http://127.0.0.1:80/api/health -H "Host: shop.example.ru" 2>/dev/null || docker exec orexa-app python -c "import urllib.request; print(urllib.request.urlopen('http://127.0.0.1:8000/api/health').read().decode())"
    echo ""
    echo "=== Диск и память ==="
    df -h /
    free -m
    echo ""
    echo "=== Последние бэкапы БД ==="
    ls -lh "${PROJECT_DIR}/backend/data/backups" 2>/dev/null | tail -n 5 || true
    ;;

  logs)
    docker logs --tail 100 -f orexa-app
    ;;

  backup)
    "${COMPOSE_DIR}/backup_db.sh"
    ;;

  cloud-backup)
    "${COMPOSE_DIR}/github_sync_backup.sh" manual
    ;;

  restart)
    cd "${COMPOSE_DIR}"
    DOMAIN="${DOMAIN:-shop.example.ru}" docker compose restart
    echo "Сервис перезапущен."
    ;;

  reset-test-orders)
    echo "Создаём страховочный бэкап перед очисткой тестовых заказов..."
    "${COMPOSE_DIR}/backup_db.sh"
    sqlite3 "${DB_FILE}" "
      PRAGMA busy_timeout=15000;
      -- Возвращаем на склад граммы/штуки из неотменённых тестовых заказов перед их удалением
      UPDATE products
      SET stock_quantity = stock_quantity + COALESCE((
        SELECT SUM(oi.quantity)
        FROM order_items oi
        JOIN orders o ON o.id = oi.order_id
        WHERE oi.product_id = products.id AND o.order_status != 'cancelled'
      ), 0);
      DELETE FROM reviews;
      DELETE FROM bonus_ledger;
      DELETE FROM order_items;
      DELETE FROM orders;
      DELETE FROM saved_addresses;
      UPDATE users SET bonus_balance_rub = 0, charity_total_rub = 0, saved_cart_json = '[]', saved_cart_updated_at = NULL, phone = NULL;
      UPDATE products SET rating_avg_x10 = 0, reviews_count = 0;
    "
    rm -f "${PROJECT_DIR}/backend/uploads/reviews/"*.jpg 2>/dev/null || true
    echo "Готово: все тестовые заказы, адреса, отзывы, тестовые фото отзывов и корзины очищены (счётчик заказов снова начнётся с #H-1001). Товары, остатки и настройки сохранены."
    ;;

  *)
    echo "Использование: $0 {status|logs|backup|cloud-backup|restart|reset-test-orders}"
    exit 1
    ;;
esac
