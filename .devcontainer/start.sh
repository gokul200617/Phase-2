#!/usr/bin/env bash
# Start the web server and the background generation worker on every Codespace start.
cd "$(dirname "$0")/.."
pkill -f "manage.py runserver" 2>/dev/null || true
pkill -f "manage.py run_worker" 2>/dev/null || true
nohup python manage.py runserver 0.0.0.0:8000 > /tmp/server.log 2>&1 &
nohup python -u manage.py run_worker > /tmp/worker.log 2>&1 &
