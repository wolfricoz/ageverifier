#!/bin/bash
cd "$(dirname "$0")" || exit 1
source venv/bin/activate

# Made when an update starts and removed when it is done, so the next run finishes an update that stopped halfway.
PENDING=.update-pending

BEFORE_PULL=$(git rev-parse HEAD)
git pull https://github.com/wolfricoz/ageverifier --rebase --force --autostash
AFTER_PULL=$(git rev-parse HEAD)

if [ "$BEFORE_PULL" != "$AFTER_PULL" ]; then
    touch "$PENDING"
fi

if [ ! -f "$PENDING" ]; then
    echo "No updates found. Skipping restart."
    exit 0
fi

echo "Updates detected. Installing dependencies..."
if ! pip install -r requirements.txt; then
    echo "pip install failed. Not restarting."
    exit 1
fi

echo "Checking the settings in .env..."
if ! python -m scripts.check_env; then
    echo "The settings in .env are not complete. Not restarting. Fix this and run update.sh again."
    exit 1
fi

if ! alembic upgrade head; then
    echo "Migration failed. Not restarting."
    exit 1
fi

echo "Restarting ageverifier..."
if ! sudo supervisorctl restart ageverifier; then
    echo "The restart failed. Run update.sh again to retry."
    exit 1
fi
rm "$PENDING"
