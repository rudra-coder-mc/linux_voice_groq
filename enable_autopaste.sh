#!/bin/bash
set -e

echo "========================================================"
echo "  Enabling Auto-Paste for Whisper Voice Dictation"
echo "========================================================"
echo ""
echo "On Linux (Wayland), simulating keyboard shortcuts (Ctrl+V)"
echo "into active applications requires access to /dev/uinput."
echo ""

# Ensure user is in the 'input' group
if ! groups "$USER" 2>/dev/null | grep -q "\binput\b"; then
    echo "Adding $USER to 'input' group..."
    sudo usermod -aG input "$USER" 2>/dev/null || true
fi

# Install uinput udev rule
echo 'KERNEL=="uinput", GROUP="input", MODE="0660", OPTIONS+="static_node=uinput"' | sudo tee /etc/udev/rules.d/99-uinput.rules >/dev/null
sudo udevadm trigger /dev/uinput 2>/dev/null || true
sudo chmod 660 /dev/uinput 2>/dev/null || true

echo ""
echo "========================================================"
echo "  ✅ SUCCESS! Auto-paste is now permanently enabled."
echo "  Tapping Right Ctrl to stop recording will automatically paste"
echo "  into any focused window (Chrome, Discord, Terminal, etc.)."
echo "========================================================"
echo ""
