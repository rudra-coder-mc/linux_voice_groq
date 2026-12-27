#!/bin/bash
set -euo pipefail

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APPS_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
ICONS_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/icons/hicolor/scalable/apps"
AUTOSTART_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/autostart"
SYSTEMD_USER_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"

mkdir -p "$APPS_DIR" "$ICONS_DIR" "$AUTOSTART_DIR" "$SYSTEMD_USER_DIR"

# Install custom app/tray icons
ICON_SRC="$APP_DIR/src/whisper_typing/assets/icons"
if [ -d "$ICON_SRC" ]; then
    cp -f "$ICON_SRC/"*.svg "$ICONS_DIR/"
    command -v gtk-update-icon-cache &>/dev/null && gtk-update-icon-cache -f -t "${XDG_DATA_HOME:-$HOME/.local/share}/icons/hicolor" &>/dev/null || true
fi

render_template() {
    local src="$1"
    local dst="$2"
    sed "s|@APP_DIR@|$APP_DIR|g" "$src" > "$dst"
}

# 1. Desktop entries for launcher, KRunner, and Wayland app_id mapping
DESKTOP_ENTRY="$APPS_DIR/whisper-voice-typing.desktop"
render_template "$APP_DIR/packaging/desktop/whisper-voice-typing.desktop.in" "$DESKTOP_ENTRY"
chmod +x "$DESKTOP_ENTRY"

APPID_ENTRY="$APPS_DIR/io.github.whispervoicetyping.desktop"
render_template "$APP_DIR/packaging/desktop/io.github.whispervoicetyping.desktop.in" "$APPID_ENTRY"

# Clear any conflicting global launch shortcut in kglobalshortcutsrc
if command -v kwriteconfig6 &>/dev/null; then
    kwriteconfig6 --file kglobalshortcutsrc --group "services" --group "whisper-voice-typing.desktop" --key "_launch" "none,none,none"
fi

if command -v kbuildsycoca6 &>/dev/null; then
    kbuildsycoca6 --noincremental || true
fi

# 2. systemd is the sole daemon owner (remove any legacy XDG autostart entry)
rm -f "$AUTOSTART_DIR/whisper-voice-typing.desktop"

SYSTEMD_SERVICE="$SYSTEMD_USER_DIR/whisper-voice-typing.service"
render_template "$APP_DIR/packaging/systemd/whisper-voice-typing.service.in" "$SYSTEMD_SERVICE"

if command -v systemctl &>/dev/null; then
    systemctl --user daemon-reload
    systemctl --user reenable whisper-voice-typing.service
    systemctl --user restart whisper-voice-typing.service
fi

# 3. Desktop launcher on ~/Desktop
if [ -d "$HOME/Desktop" ]; then
    DESKTOP_ICON="$HOME/Desktop/Whisper Voice Typing.desktop"
    cp -f "$DESKTOP_ENTRY" "$DESKTOP_ICON"
    chmod +x "$DESKTOP_ICON"
    gio set "$DESKTOP_ICON" metadata::trusted true 2>/dev/null || true
fi

echo "✅ Whisper Voice Typing configured and restarted:"
echo "   • Systemd user service: whisper-voice-typing.service (graphical-session.target)"
echo "   • KRunner keywords: voice, speech, dictation, whisper, notes"
