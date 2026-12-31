#!/bin/bash
cd "$(dirname "$0")" || exit 1
if ! source venv/bin/activate; then
    echo "venv/bin/activate is missing. Not updating."
    exit 1
fi

# Made when an update starts and removed when it is done, so the next run finishes an update that stopped halfway.
PENDING=.update-pending

# Someone is resolving a conflict by hand. The abort below would throw that work away.
if [ -d "$(git rev-parse --git-path rebase-merge)" ] || [ -d "$(git rev-parse --git-path rebase-apply)" ]; then
    echo "A git rebase is still in progress here. Finish it or run 'git rebase --abort'. Not updating."
    exit 1
fi

BEFORE_PULL=$(git rev-parse HEAD)
if ! git pull https://github.com/wolfricoz/ageverifier --rebase --force --autostash; then
    # After a conflict with a local commit the files are full of conflict markers; go back to the version that runs.
    git rebase --abort 2>/dev/null
    echo "git pull failed, see above. Nothing was updated. Not restarting."
    exit 1
fi

# git pull also reports success when the local edits it put aside no longer fit the new version.
CONFLICTS=$(git diff --name-only --diff-filter=U)
if [ -n "$CONFLICTS" ]; then
    # The edits are still in the stash, so the old version and the edits can both be put back.
    git reset --quiet --hard "$BEFORE_PULL"
    if ! git stash pop --quiet; then
        echo "Your local edits could not be put back. They are safe in 'git stash list'."
    fi
    echo "Local edits on this server clash with the update in:"
    echo "$CONFLICTS"
    echo "Nothing was updated. Not restarting. Undo or commit those edits elsewhere, then run update.sh again."
    exit 1
fi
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
