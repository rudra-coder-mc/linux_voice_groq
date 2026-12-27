#!/bin/bash
set -euo pipefail

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$APP_DIR"

echo "=== Installing Whisper Voice-to-Text (Groq Turbo) ==="

# 1. Install system dependencies (uses GTK4 + Libadwaita + LayerShell, no tkinter required)
if command -v dnf &>/dev/null; then
    echo "• Installing system packages (Fedora)..."
    sudo dnf install -y \
        ffmpeg wl-clipboard pulseaudio-utils libnotify \
        python3-requests python3-dbus python3-gobject python3-cairo \
        gtk4 libadwaita gtk4-layer-shell
elif command -v apt-get &>/dev/null; then
    echo "• Installing system packages (Ubuntu/Debian)..."
    sudo apt-get update -y
    sudo apt-get install -y \
        ffmpeg wl-clipboard pulseaudio-utils libnotify-bin \
        python3-requests python3-dbus python3-gi python3-cairo \
        gir1.2-gtk-4.0 gir1.2-adw-1 gir1.2-gtk4layershell-1.0
elif command -v pacman &>/dev/null; then
    echo "• Installing system packages (Arch)..."
    sudo pacman -S --needed --noconfirm \
        ffmpeg wl-clipboard libpulse libnotify \
        python-requests python-dbus python-gobject python-cairo \
        gtk4 libadwaita gtk4-layer-shell
else
    echo "⚠️ Unsupported package manager; install ffmpeg, wl-clipboard, libpulse, libnotify, requests, dbus-python, PyGObject, PyCairo, GTK4, Libadwaita, and gtk4-layer-shell manually."
fi

# 2. Verify Python runtime bindings
python3 - <<'PY'
import cairo, dbus, gi, requests
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
print("• Verified system Python GTK4/Libadwaita/Cairo/DBus/requests bindings.")
PY

# 3. Ensure helper scripts are executable
chmod +x "$APP_DIR/toggle.sh" "$APP_DIR/setup_shortcut.sh" "$APP_DIR/enable_autopaste.sh"

# 4. Add user to 'input' group for evdev (Right Ctrl listener) and /dev/uinput
if ! groups "$USER" 2>/dev/null | grep -q "\binput\b"; then
    echo "• Adding $USER to 'input' group for Right Ctrl dictation..."
    sudo usermod -aG input "$USER"
fi

# 5. Configure systemd service, desktop entries, and KRunner metadata
"$APP_DIR/setup_shortcut.sh"

# 6. Optional auto-paste udev rule setup
read -p "Configure direct auto-paste (/dev/uinput udev rule)? [Y/n]: " -r ENABLE_AP
ENABLE_AP=${ENABLE_AP:-Y}
if [[ "$ENABLE_AP" =~ ^[Yy]$ ]]; then
    "$APP_DIR/enable_autopaste.sh"
fi

echo "=== Installation Complete! ==="
echo "• Start/stop dictating: Tap Right Ctrl"
echo "• Service status:       systemctl --user status whisper-voice-typing.service"
