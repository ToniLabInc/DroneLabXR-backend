#!/usr/bin/env bash
# Rebuild flask_chat_app/static/css/app.css (only needed after changing CSS classes
# in the dashboard templates/JS). Downloads the Tailwind CSS standalone CLI once.
. "$(dirname "$0")/lib.sh"

TAILWIND_VERSION=v3.4.17
CACHE="${XDG_CACHE_HOME:-$HOME/.cache}/dlxr"
CLI="$CACHE/tailwindcss-$TAILWIND_VERSION"
case "$(uname -m)" in
    x86_64) ARCH=x64 ;;
    aarch64|arm64) ARCH=arm64 ;;
    *) die "unsupported CPU architecture $(uname -m)" ;;
esac

if [ ! -x "$CLI" ]; then
    mkdir -p "$CACHE"
    info "downloading Tailwind CSS $TAILWIND_VERSION"
    curl -fsSL -o "$CLI" "https://github.com/tailwindlabs/tailwindcss/releases/download/$TAILWIND_VERSION/tailwindcss-linux-$ARCH"
    chmod +x "$CLI"
fi

cd "$ROOT_DIR/flask_chat_app"
"$CLI" -c tailwind.config.js -i static/css/app.src.css -o static/css/app.css --minify
info "wrote flask_chat_app/static/css/app.css"
