#!/bin/bash
# Wrapper to trigger Whisper Voice Typing toggle
APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
python3 "$APP_DIR/whisper_app.py" --toggle
