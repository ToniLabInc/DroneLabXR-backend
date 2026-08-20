#!/bin/bash
set -e

# substitute env variables in configuration
envsubst < /opt/learninglocker/.env.template > /opt/learninglocker/.env

# fill up storage directory if it's an empty volume
if [ -z "$(ls -A /opt/learninglocker/storage)" ]; then
    cp -r /opt/learninglocker/storage.template/* /opt/learninglocker/storage/
fi

# if starting the UI, run the required port proxy (socat) and UI server inline
if [ "$1" = "./entrypoint-ui.sh" ] || [ "$1" = "ui" ]; then
    socat TCP4-LISTEN:8080,fork TCP4:ll_api:8080 &
    exec node ui/dist/server
fi

exec "$@"

