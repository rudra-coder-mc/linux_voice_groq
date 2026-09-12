#!/bin/bash
# High-speed toggle for Whisper Voice Typing (<2ms via UNIX socket)
SOCKET_PATH="/tmp/groq_whisper_typing.sock"

if [ -S "$SOCKET_PATH" ]; then
    if command -v nc >/dev/null 2>&1; then
        echo "TOGGLE" | nc -U "$SOCKET_PATH" >/dev/null 2>&1 && exit 0
    fi
fi

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
exec python3 "$APP_DIR/whisper_app.py" --toggle
