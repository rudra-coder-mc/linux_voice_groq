#!/bin/bash
set -e

echo "========================================================"
echo "  Enabling Auto-Paste for Whisper Voice Dictation"
echo "========================================================"
echo ""
echo "On Linux (Wayland), simulating keyboard shortcuts (Ctrl+V)"
echo "into active applications requires access to /dev/uinput."
echo "Your user is already in the 'input' group."
echo ""
echo "Please enter your sudo password to enable this rule once:"
echo ""

echo 'KERNEL=="uinput", GROUP="input", MODE="0660", OPTIONS+="static_node=uinput"' | sudo tee /etc/udev/rules.d/99-uinput.rules
sudo udevadm trigger /dev/uinput
sudo chmod 660 /dev/uinput

echo ""
echo "========================================================"
echo "  ✅ SUCCESS! Auto-paste is now permanently enabled."
echo "  The second Super+Space click will now directly paste"
echo "  into any focused window (Chrome, Discord, Kate, etc.)."
echo "========================================================"
echo ""
read -p "Press Enter to close this window..."
