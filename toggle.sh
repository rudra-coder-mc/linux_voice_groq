#!/bin/bash
# High-speed toggle for Whisper Voice Typing (<2ms via UNIX socket)
set -euo pipefail

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
export PYTHONPATH="$APP_DIR/src${PYTHONPATH:+:$PYTHONPATH}"
if [ -n "${XDG_RUNTIME_DIR:-}" ]; then
    SOCKET_PATH="$XDG_RUNTIME_DIR/whisper-voice-typing/daemon.sock"
else
    SOCKET_PATH="/tmp/whisper-voice-typing-$(id -u)/daemon.sock"
fi

if [ -S "$SOCKET_PATH" ] && command -v nc >/dev/null 2>&1; then
    printf 'TOGGLE\n' | nc -U "$SOCKET_PATH" >/dev/null 2>&1 && exit 0
fi

exec python3 -m whisper_typing --toggle
