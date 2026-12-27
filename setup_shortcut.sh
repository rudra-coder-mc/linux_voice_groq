#!/bin/bash
set -e

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APPS_DIR="$HOME/.local/share/applications"
ICONS_DIR="$HOME/.local/share/icons/hicolor/scalable/apps"
AUTOSTART_DIR="$HOME/.config/autostart"
SYSTEMD_USER_DIR="$HOME/.config/systemd/user"

mkdir -p "$APPS_DIR"
mkdir -p "$ICONS_DIR"
mkdir -p "$AUTOSTART_DIR"
mkdir -p "$SYSTEMD_USER_DIR"

# Install custom app/tray icons
if [ -d "$APP_DIR/icons" ]; then
    cp -f "$APP_DIR/icons/"*.svg "$ICONS_DIR/"
    command -v gtk-update-icon-cache &>/dev/null && gtk-update-icon-cache -f -t "$HOME/.local/share/icons/hicolor" &>/dev/null || true
fi

# 1. Desktop Entry for Application Launcher & KRunner (Alt+Space search)
DESKTOP_ENTRY="$APPS_DIR/whisper-voice-typing.desktop"

cat <<EOF > "$DESKTOP_ENTRY"
[Desktop Entry]
Type=Application
Name=Voice Typing & Dictation (Whisper AI)
GenericName=Voice to Text Dictation & Notes
Comment=Fast AI Voice-to-Text dictation and voice notepad powered by Groq Whisper Turbo
Exec=/usr/bin/python3 $APP_DIR/whisper_app.py
Icon=whisper-voice-typing
StartupWMClass=io.github.whispervoicetyping
Terminal=false
Categories=Utility;Audio;Office;Accessibility;
Keywords=voice;speech;dictate;dictation;whisper;typing;audio;groq;microphone;mic;notes;record;talk;stt;sound;
StartupNotify=false
Actions=ToggleRecord;ShowNotepad;

[Desktop Action ToggleRecord]
Name=Start / Stop Voice Recording
Exec=$APP_DIR/toggle.sh
Icon=media-record

[Desktop Action ShowNotepad]
Name=Open Voice Notepad & Settings
Exec=/usr/bin/python3 $APP_DIR/whisper_app.py --show
Icon=accessories-text-editor
EOF

chmod +x "$DESKTOP_ENTRY"

# Alias desktop file matching the Wayland app_id so KDE Plasma's taskbar resolves the custom icon
APPID_ENTRY="$APPS_DIR/io.github.whispervoicetyping.desktop"
cat <<EOF > "$APPID_ENTRY"
[Desktop Entry]
Type=Application
Name=Voice Typing & Dictation (Whisper AI)
Exec=/usr/bin/python3 $APP_DIR/whisper_app.py --show
Icon=whisper-voice-typing
StartupWMClass=io.github.whispervoicetyping
Terminal=false
NoDisplay=true
EOF

# Clean up any conflicting global launch shortcut in kglobalshortcutsrc
if command -v kwriteconfig6 &>/dev/null; then
    kwriteconfig6 --file kglobalshortcutsrc --group "services" --group "whisper-voice-typing.desktop" --key "_launch" "none,none,none"
fi

# Rebuild KDE service cache
if command -v kbuildsycoca6 &>/dev/null; then
    kbuildsycoca6 --noincremental
fi

# 2. Configure Autostart on Boot / Login (XDG Autostart & Systemd User Service)
# systemd is the sole daemon owner. A second XDG autostart launches a duplicate
# dictation tray item and races for the IPC socket.
rm -f "$AUTOSTART_DIR/whisper-voice-typing.desktop"

SYSTEMD_SERVICE="$SYSTEMD_USER_DIR/whisper-voice-typing.service"
cat <<EOF > "$SYSTEMD_SERVICE"
[Unit]
Description=Whisper Voice Typing Daemon (Groq Turbo)
After=graphical-session.target pipewire.service
PartOf=graphical-session.target

[Service]
Type=simple
ExecStart=/usr/bin/python3 $APP_DIR/whisper_app.py --daemon
Restart=on-failure
RestartSec=3
Environment=PYTHONUNBUFFERED=1

[Install]
WantedBy=graphical-session.target
EOF

if command -v systemctl &>/dev/null; then
    systemctl --user daemon-reload || true
    systemctl --user reenable whisper-voice-typing.service || true
    systemctl --user restart whisper-voice-typing.service || true
fi

# 3. Create desktop launcher on ~/Desktop
DESKTOP_ICON="$HOME/Desktop/Whisper Voice Typing.desktop"
cp -f "$DESKTOP_ENTRY" "$DESKTOP_ICON"
chmod +x "$DESKTOP_ICON"
gio set "$DESKTOP_ICON" metadata::trusted true 2>/dev/null || true

echo "✅ Whisper Voice Typing successfully registered:"
echo "   • Autostart on login enabled via systemd (graphical-session.target)"
echo "   • Searchable in KRunner (Alt+Space) with keywords 'voice', 'speech', 'whisper', etc."
echo "   • Desktop icon created at ~/Desktop/Whisper Voice Typing.desktop"
