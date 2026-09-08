#!/bin/bash
set -e

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$APP_DIR"

echo "=========================================================="
echo "  🎙️ Installing Whisper Voice-to-Text (Groq Turbo)"
echo "=========================================================="
echo ""

# 1. Check Python 3
if ! command -v python3 &>/dev/null; then
    echo "❌ Python 3 is required. Please install python3."
    exit 1
fi

# 2. Check & install Python dependencies
echo "📦 Checking Python requirements..."
python3 -m pip install -r requirements.txt --quiet --user || true

# 3. Check system dependencies
MISSING_PKGS=()
for pkg in ffmpeg wl-copy paplay notify-send; do
    if ! command -v "$pkg" &>/dev/null; then
        MISSING_PKGS+=("$pkg")
    fi
done

if [ ${#MISSING_PKGS[@]} -ne 0 ]; then
    echo "⚠️ The following system utilities were not found: ${MISSING_PKGS[*]}"
    echo "   On Fedora: sudo dnf install -y ffmpeg wl-clipboard pulseaudio-utils libnotify"
    echo "   On Ubuntu/Debian: sudo apt install -y ffmpeg wl-clipboard pulseaudio-utils libnotify-bin"
    echo "   On Arch: sudo pacman -S --needed ffmpeg wl-clipboard libpulse libnotify"
fi

# 4. Make scripts executable
chmod +x "$APP_DIR/whisper_app.py"
chmod +x "$APP_DIR/toggle.sh"
chmod +x "$APP_DIR/setup_shortcut.sh"
chmod +x "$APP_DIR/enable_autopaste.sh"

# 5. Register KDE Plasma shortcut and desktop launcher
echo "🔧 Configuring Super+Space shortcut and desktop launcher..."
"$APP_DIR/setup_shortcut.sh"

# 6. Optional auto-paste udev rule setup
echo ""
read -p "❓ Do you want to enable Direct Auto-Paste (Ctrl+V simulation without root)? [Y/n]: " -r ENABLE_AP
ENABLE_AP=${ENABLE_AP:-Y}
if [[ "$ENABLE_AP" =~ ^[Yy]$ ]]; then
    "$APP_DIR/enable_autopaste.sh" || true
fi

echo ""
echo "=========================================================="
echo "  🎉 Installation Complete!"
echo "=========================================================="
echo "• Start dictating anywhere: Press Super + Space"
echo "• Finish & Auto-Paste: Press Super + Space again"
echo "• Open Notepad / Settings: Double-click 'Whisper Voice Typing' on your Desktop"
echo "=========================================================="
