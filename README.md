# 🎙️ Whisper Voice-to-Text & Notepad for Linux (Groq Turbo)

Ultra-fast voice dictation and notepad for Linux (KDE Wayland / X11), powered by **Groq's Whisper Large V3 Turbo** (`whisper-large-v3-turbo`).

Dictate anywhere with a single global toggle hotkey (**`Super + Space`**). When you finish speaking, the text is **automatically pasted into your active input field** and saved to your voice notes!

---

## ✨ Features

- ⚡ **Near-Instant Transcription**: Uses Groq's high-speed LPU inference with `whisper-large-v3-turbo`.
- ⌨️ **Single-Hotkey Toggle**: Press `Super + Space` (Windows key + Space) to start recording, press `Super + Space` again to stop, transcribe, and paste.
- 🎯 **Direct Auto-Paste (`Ctrl + V`)**: Automatically simulates paste into whatever text box, editor, browser, terminal, or chat window you have open.
- 📋 **Wayland & X11 Clipboard**: Every transcription is immediately copied to your clipboard (`wl-copy`) for instant manual pasting anytime.
- 💊 **Floating Modern HUD**: Non-intrusive, unfocusable status pill at the top of your screen showing recording timer, transcription status, and snippets.
- 📝 **Integrated Voice Notepad**: Built-in notepad with dark mode that keeps a chronological history of your dictations, saved to `~/Desktop/Voice_Notes.txt`.
- 🔔 **Desktop Audio & Notifications**: Subtle sound cues when starting/stopping recording, plus system notification previews.

---

## 🚀 Quick Install (On Any Linux Desktop)

Clone the repository and run the automated installer:

```bash
git clone https://github.com/<your-username>/whisper-voice-typing.git
cd whisper-voice-typing
./install.sh
```

The installer will:
1. Check and install dependencies (`ffmpeg`, `wl-clipboard`, `paplay`, `requests`).
2. Register the global `Super + Space` shortcut in KDE Plasma 6.
3. Create the desktop launcher icon on your Desktop.
4. Optionally configure the `/dev/uinput` udev rule for direct auto-pasting.

---

## 🔑 Groq API Key Setup

You can set your Groq API key in any of these ways:

1. **In the GUI (Easiest)**:
   - Launch the app from your application menu or desktop icon.
   - Go to **⚙️ Settings**.
   - Paste your key (starts with `gsk_...`) and click **🔍 Test Key**.
2. **Via Text File**:
   - Save your key in `~/Documents/groq api_key` (the app checks this automatically).
3. **Via Environment Variable**:
   ```bash
   export GROQ_API_KEY="gsk_..."
   ```

---

## 🛠️ Direct Auto-Paste Setup

In Linux (Wayland), simulating keystrokes into active windows requires access to `/dev/uinput`. To enable this with your user account:

```bash
echo 'KERNEL=="uinput", GROUP="input", MODE="0660", OPTIONS+="static_node=uinput"' | sudo tee /etc/udev/rules.d/99-uinput.rules
sudo udevadm trigger /dev/uinput
sudo chmod 660 /dev/uinput
```

*(You can also simply click **"🚀 Enable Direct Auto-Paste"** in the app's Settings tab).*

---

## 📂 Project Structure

```
whisper-voice-typing/
├── whisper_app.py        # Core application, HUD, GUI, and audio engine
├── toggle.sh             # Fast CLI toggle executed by Super+Space
├── setup_shortcut.sh     # KDE Plasma 6 shortcut & desktop icon installer
├── enable_autopaste.sh   # 1-time udev rule config for uinput auto-paste
├── install.sh            # Complete installer for fresh Linux machines
├── publish_to_github.sh  # Script to publish this repo with GitHub CLI
├── requirements.txt      # Python dependencies
└── README.md             # Project documentation
```

---

## 📜 License

MIT License. Feel free to use, modify, and distribute.
