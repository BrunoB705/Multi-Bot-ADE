#!/usr/bin/env bash
set -euo pipefail

# Backup rotativo de PostgreSQL 18 para Multi-Bot ADE (mb-ade)
BACKUP_DIR="${ADE_BACKUP_DIR:-./backups}"
RETENTION_DAYS="${ADE_BACKUP_RETENTION_DAYS:-14}"
CONTAINER_NAME="${ADE_DB_CONTAINER:-mb-ade-db-1}"
PG_USER="${POSTGRES_USER:-ade}"
PG_DB="${POSTGRES_DB:-mb_ade}"

mkdir -p "${BACKUP_DIR}"
TIMESTAMP="$(date +%Y%m%d_%H%M%S)"
OUT_FILE="${BACKUP_DIR}/${PG_DB}_${TIMESTAMP}.dump"

echo "Generando backup en ${OUT_FILE}..."
docker exec "${CONTAINER_NAME}" pg_dump -U "${PG_USER}" -d "${PG_DB}" -Fc > "${OUT_FILE}"

echo "Limpiando backups con más de ${RETENTION_DAYS} días..."
find "${BACKUP_DIR}" -name "${PG_DB}_*.dump" -type f -mtime +"${RETENTION_DAYS}" -delete

echo "Backup completado correctamente: ${OUT_FILE}"
