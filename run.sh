#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
PY="${PYTHON:-python3}"
if [ ! -d .venv ]; then
  echo "[setup] 创建虚拟环境 .venv ..."
  "$PY" -m venv .venv
fi
# shellcheck disable=SC1091
source .venv/bin/activate
python -m pip install -q --disable-pip-version-check -r requirements.txt
HOST="${HOST:-127.0.0.1}"
PORT="${PORT:-8799}"
echo "[start] LumenDraft -> http://${HOST}:${PORT}"
exec python server.py --host "$HOST" --port "$PORT" "$@"
