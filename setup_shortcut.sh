#!/bin/bash
set -e

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APPS_DIR="$HOME/.local/share/applications"
KGLOBAL_DIR="$HOME/.local/share/kglobalaccel"

mkdir -p "$APPS_DIR"
mkdir -p "$KGLOBAL_DIR"

DESKTOP_ENTRY="$APPS_DIR/whisper-voice-typing.desktop"

cat <<EOF > "$DESKTOP_ENTRY"
[Desktop Entry]
Type=Application
Name=Whisper Voice Typing
GenericName=Voice to Text Dictation
Comment=Voice-to-Text using Groq Whisper Large V3 Turbo with Super+Space
Exec=$APP_DIR/toggle.sh
Icon=audio-input-microphone
Terminal=false
Categories=Utility;AudioVideo;
StartupNotify=false
X-KDE-GlobalAccel-CommandShortcut=true
X-KDE-Shortcuts=Meta+Space
EOF

chmod +x "$DESKTOP_ENTRY"
cp -f "$DESKTOP_ENTRY" "$KGLOBAL_DIR/whisper-voice-typing.desktop"

# Register shortcut in KDE Plasma 6
kwriteconfig6 --file kglobalshortcutsrc --group "services" --group "whisper-voice-typing.desktop" --key "_launch" "Meta+Space,Meta+Space,Whisper Voice Typing"

# Rebuild KDE service cache and reconfigure KWin
if command -v kbuildsycoca6 &>/dev/null; then
    kbuildsycoca6 --noincremental
fi

if command -v qdbus-qt6 &>/dev/null; then
    qdbus-qt6 org.kde.KWin /KWin org.kde.KWin.reconfigure 2>/dev/null || true
fi

# Create desktop launcher on ~/Desktop
DESKTOP_ICON="$HOME/Desktop/Whisper Voice Typing.desktop"
cat <<EOF > "$DESKTOP_ICON"
[Desktop Entry]
Type=Application
Name=Whisper Voice Typing & Notepad
Comment=Voice-to-Text Dictation (Groq Whisper Turbo)
Exec=$APP_DIR/whisper_app.py
Icon=audio-input-microphone
Terminal=false
Categories=Utility;
EOF
chmod +x "$DESKTOP_ICON"

echo "✅ Super+Space shortcut and desktop launcher successfully configured!"
