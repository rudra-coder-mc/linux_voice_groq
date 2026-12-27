#!/bin/bash
set -euo pipefail

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

echo "=== Enabling Auto-Paste for Whisper Voice Dictation ==="
echo "Configuring /dev/uinput permissions via udev rule for Ctrl+V auto-paste."

if ! groups "$USER" 2>/dev/null | grep -q "\binput\b"; then
    echo "Adding $USER to 'input' group..."
    sudo usermod -aG input "$USER"
fi

sudo install -m 0644 "$APP_DIR/packaging/udev/99-uinput.rules" /etc/udev/rules.d/99-uinput.rules
sudo udevadm control --reload-rules
sudo udevadm trigger /dev/uinput 2>/dev/null || true

echo "✅ Auto-paste rule installed. Log out and back in if you were just added to the 'input' group."
