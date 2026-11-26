#!/usr/bin/env bash
# Render build: install, prepare static files, and bake the demo data into the deploy.
# (Render's free plan has no permanent disk: every restart returns to this freshly built demo.)
set -o errexit
pip install --upgrade pip
pip install -r requirements.txt
python manage.py collectstatic --no-input
python manage.py migrate --no-input
python manage.py seed_demo --works "${NN_DEMO_WORKS:-20}"
