#!/usr/bin/env bash
# One-time setup for a Codespace: dependencies, database, SYNTHETIC demo data.
set -e
pip install -r requirements.txt
python manage.py migrate
python manage.py seed_demo || true   # refuses if demo data already exists
