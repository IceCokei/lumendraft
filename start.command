#!/usr/bin/env bash
cd "$(dirname "$0")"
PORT="${PORT:-8799}"
( sleep 1.4; open "http://127.0.0.1:${PORT}" >/dev/null 2>&1 || true ) &
exec ./run.sh "$@"
