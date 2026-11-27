#!/usr/bin/env bash
# Render build: install, prepare static files, migrate, and create the demo when the database is empty.
#  - Default (no DATABASE_URL): built-in SQLite → a fresh demo on every deploy/restart.
#  - With Supabase (DATABASE_URL + NN_S3_*): data and photos are permanent; the demo is created only once.
set -o errexit
pip install --upgrade pip
pip install -r requirements.txt
python manage.py collectstatic --no-input
python manage.py migrate --no-input
python manage.py seed_if_empty
