#!/usr/bin/env bash
set -euo pipefail

DATA_DIR="${DATA_DIR:-/data}"
PORT="${PORT:-8099}"
PUID="${PUID:-0}"
PGID="${PGID:-0}"
UMASK="${UMASK:-022}"

umask "${UMASK}"
mkdir -p "${DATA_DIR}"

run_server() {
  exec /opt/venv/bin/uvicorn app.main:app \
    --host 0.0.0.0 \
    --port "${PORT}" \
    --proxy-headers \
    --forwarded-allow-ips="*"
}

if [ "${PUID}" = "0" ] && [ "${PGID}" = "0" ]; then
  echo "[entrypoint] running as root, data=${DATA_DIR}, port=${PORT}"
  run_server
fi

# Create the runtime user inside the container.  The numeric UID/GID is what
# matters for the CD2 FUSE mount; the name is only cosmetic.
if ! getent group "${PGID}" >/dev/null 2>&1; then
  groupadd -o -g "${PGID}" myrename >/dev/null 2>&1 || true
fi
if ! getent passwd "${PUID}" >/dev/null 2>&1; then
  useradd -o -u "${PUID}" -g "${PGID}" -M -s /usr/sbin/nologin myrename >/dev/null 2>&1 || true
fi

chown -R "${PUID}:${PGID}" "${DATA_DIR}" 2>/dev/null || true

echo "[entrypoint] running as ${PUID}:${PGID}, data=${DATA_DIR}, port=${PORT}"
exec gosu "${PUID}:${PGID}" /opt/venv/bin/uvicorn app.main:app \
  --host 0.0.0.0 \
  --port "${PORT}" \
  --proxy-headers \
  --forwarded-allow-ips="*"
