#!/usr/bin/env bash
set -o errexit

echo "Installing dependencies..."
pip install -r requirements.txt

echo "Applying database migrations..."
python manage.py migrate --noinput

echo "Collecting static files..."
python manage.py collectstatic --noinput

# Hosts without a shell (Render free) cannot run createsuperuser by hand. Set DJANGO_SUPERUSER_USERNAME,
# DJANGO_SUPERUSER_EMAIL and DJANGO_SUPERUSER_PASSWORD once; an existing user is left alone. Remove them afterwards.
if [ -n "${DJANGO_SUPERUSER_USERNAME:-}" ] && [ -n "${DJANGO_SUPERUSER_PASSWORD:-}" ]; then
  echo "Creating the platform operator account if it does not exist..."
  python manage.py createsuperuser --noinput || echo "(not created: it probably exists already)"
fi

echo "Build completed successfully."
