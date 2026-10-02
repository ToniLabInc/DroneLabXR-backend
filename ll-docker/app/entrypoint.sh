#!/bin/bash
# Learning Locker containers (api, ui, worker, setup).
set -euo pipefail

STORAGE=/opt/learninglocker/storage
if [ -z "$(ls -A "$STORAGE")" ]; then
    cp -r /opt/learninglocker/storage.template/. "$STORAGE/"
fi

exec "$@"
