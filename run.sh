#!/bin/sh
cd "$(dirname "$0")" && set -a && . ./.env && set +a
exec venv/bin/gunicorn -w 1 --threads 8 --timeout 900 -b "${BIND:-127.0.0.1:8000}" app:app
