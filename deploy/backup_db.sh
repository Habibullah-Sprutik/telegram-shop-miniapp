#!/usr/bin/env bash
set -euo pipefail

# Безопасное горячее резервное копирование базы SQLite WAL без остановки бота
PROJECT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
DB_FILE="${PROJECT_DIR}/backend/data/orexa.db"
BACKUP_DIR="${PROJECT_DIR}/backend/data/backups"

mkdir -p "${BACKUP_DIR}"

if [ -f "${DB_FILE}" ]; then
  STAMP="$(date +%Y-%m-%d_%H-%M-%S)"
  sqlite3 "${DB_FILE}" ".backup '${BACKUP_DIR}/orexa_${STAMP}.db'"
  gzip -f "${BACKUP_DIR}/orexa_${STAMP}.db"
  # Храним архивы за последние 14 суток
  find "${BACKUP_DIR}" -name "orexa_*.db.gz" -mtime +14 -delete
  echo "Backup saved: ${BACKUP_DIR}/orexa_${STAMP}.db.gz"
fi
