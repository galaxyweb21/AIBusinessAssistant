#!/usr/bin/env bash
# Database backup. The previous version of this file duplicated the build script
# (including `makemigrations`) and wrote to a Docker path; it now just calls the
# management command. Copy the output off this server (S3, another host).
set -o errexit
cd "$(dirname "$0")"
python manage.py backup_database "$@"
