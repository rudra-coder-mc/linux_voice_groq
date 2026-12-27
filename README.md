# 🎙️ Whisper Voice-to-Text & Notepad for Linux (Groq Turbo)

Ultra-fast, native AI voice dictation and voice notepad for Linux (**Fedora / Ubuntu / Arch**; KDE Wayland & X11), powered by **Groq's Whisper Large V3 Turbo** (`whisper-large-v3-turbo`).

Dictate anywhere by simply tapping the **`Right Ctrl`** key (both Alt keys remain completely untouched for system shortcuts and menus). When you stop speaking, your audio is compressed on-the-fly with FFmpeg (8x–10x smaller payload for near-instant upload) and **automatically pasted into your active cursor position** (browser, terminal, editor, Discord, etc.)!

---

## ✨ Key Features

- ⚡ **Near-Instant Inference**: Transcribes speech in under 300ms using Groq's high-speed LPU inference with `whisper-large-v3-turbo`.
- ✨ **AI Transcript Polishing (Wispr Flow Style)**: Optionally runs a fast second pass on Groq (`qwen/qwen3.8-27b` by default, or `openai/gpt-oss-120b` / `openai/gpt-oss-20b`) to remove filler words, resolve self-corrections ("sorry, not 3, make it 4"), fix homophones using custom terms, and format spoken lists cleanly—falling back safely to the raw Whisper transcript if the request fails.
- 🗜️ **Built-in FFmpeg Audio Compression**: Automatically converts raw WAV audio to speech-optimized 32kbps audio on-the-fly, reducing file size by **8x–10x** (from 1–2 MB down to ~100 KB) in ~150ms. Eliminates network latency and upload delays.
- ⌨️ **Single-Key Toggle (`Tap Right Ctrl`)**: Tap `Right Ctrl` once to start dictation; tap again to stop, transcribe, and paste. Both Alt keys are excluded so normal shortcuts and Electron menu bars are never triggered, and holding `Right Ctrl` with another key still works as a normal Ctrl shortcut.
- 🎯 **Direct Auto-Paste (`Ctrl + V`)**: Simulates native keystrokes via `/dev/uinput` to directly type the transcribed text into whatever window is focused.
- 📋 **Wayland & X11 Clipboard**: Every transcription is simultaneously copied to your system clipboard (`wl-copy`) for instant manual pasting anytime.
- 🚀 **Autostart on Boot / Login**: Managed via a persistent systemd user service (`whisper-voice-typing.service`) and XDG Autostart. Automatically starts when you log in and recovers on failure.
- 🔍 **KRunner (`Alt + Space`) Search Integration**: Packaged with FreeDesktop application metadata and indexed under keywords: `voice`, `speech`, `dictation`, `whisper`, `notes`, `typing`. Just press `Alt + Space`, type `voice`, and hit Enter to open the app.
- 🎙️ **KDE Panel / System Tray Widget**: Native StatusNotifierItem in your bottom system tray showing active recording state, quick dictation toggle, and menu options.
- 💊 **Floating Modern HUD**: Non-intrusive, unfocusable status pill at the top of your screen showing recording timer, compression status, and previews.
- 📝 **Integrated Voice Notepad**: Built-in notepad with dark mode that keeps a chronological history of your dictations, saved to `~/Desktop/Voice_Notes.txt`.

---

## 🚀 One-Line Installation (Fresh PC or Reinstall)

To set up this entire voice pipeline on a fresh Linux PC or new OS installation:

```bash
git clone https://github.com/rudra-coder-mc/linux_voice_groq.git
cd linux_voice_groq
./install.sh
```

### System Package Prerequisites

The installer will verify dependencies automatically. If needed, you can install them manually:

- **Fedora**:
  ```bash
  sudo dnf install -y ffmpeg wl-clipboard pulseaudio-utils libnotify python3-tkinter python3-requests
  ```
- **Ubuntu / Debian**:
  ```bash
  sudo apt install -y ffmpeg wl-clipboard pulseaudio-utils libnotify-bin python3-tk python3-requests python3-dbus
  ```
- **Arch Linux**:
  ```bash
  sudo pacman -S --needed ffmpeg wl-clipboard libpulse libnotify tk python-requests python-dbus
  ```

---

## 🔑 Groq API Key Setup

A free Groq Cloud API key provides lightning-fast transcription:

1. Get a free API key at [console.groq.com/keys](https://console.groq.com/keys).
2. Configure it in any of the following ways:
   - **In the GUI (Easiest)**: Press `Alt + Space`, type `voice`, click **⚙️ Settings**, paste your key, and click **🔍 Test Key**.
   - **Via Text File**: Save your key in `~/Documents/groq api_key`.
   - **Via Environment Variable**:
     ```bash
     export GROQ_API_KEY="gsk_..."
     ```

---

## 🛠️ How to Use

| Action | Shortcut / Trigger |
| :--- | :--- |
| **Start / Stop Voice Dictation** | **Tap `Right Ctrl`** |
| **Search & Open App Window** | **`Alt + Space`** → Type `voice` → Press Enter |
| **Desktop Launcher** | Double-click **`Whisper Voice Typing`** on your Desktop |
| **System Tray Widget** | Click the microphone icon in your bottom taskbar |
| **Command Line Toggle** | `/home/for-coding/Desktop/whisper-voice-typing/toggle.sh` |

---

## ⚙️ Service Management

The app runs as a lightweight, background daemon managed by systemd:

```bash
# Check service status & live compression logs
systemctl --user status whisper-voice-typing.service

# View live dictation and upload logs
journalctl --user -u whisper-voice-typing.service -f

# Restart the background service
systemctl --user restart whisper-voice-typing.service

# Stop or disable
systemctl --user stop whisper-voice-typing.service
```

---

## 📁 Repository Structure

```
linux_voice_groq/
├── whisper_app.py        # Core application, HUD, FFmpeg audio compression, evdev listener, and GUI
├── toggle.sh             # Fast IPC trigger (<2ms UNIX socket client)
├── setup_shortcut.sh     # Registers systemd autostart, KRunner app entry, and desktop icons
├── enable_autopaste.sh   # 1-time udev rule configuration for /dev/uinput direct auto-paste
├── install.sh            # Automated 1-command installer for fresh machines
├── publish_to_github.sh  # GitHub repository sync script
├── requirements.txt      # Python dependencies
└── README.md             # Complete documentation and setup guide
```

---

## 📜 License

MIT License. Designed for personal productivity and seamless Linux voice workflows.
