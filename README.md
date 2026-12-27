# Whisper Voice-to-Text & Notepad for Linux (Groq Turbo)

Fast native AI voice dictation and voice notepad for Linux (**Fedora / Ubuntu / Arch**; KDE Wayland & X11), powered by **Groq's Whisper Large V3 Turbo** (`whisper-large-v3-turbo`).

Tap **`Right Ctrl`** anywhere to start speaking, then tap again to stop. Your audio is encoded directly to **24 kbps Opus/Ogg** (or MP3 fallback) in real time with FFmpeg while streaming live mic levels to the HUD — eliminating the post-recording conversion step — then transcribed via Groq, optionally polished by a fast second-pass LLM, copied to the clipboard (`wl-copy` / `xclip`), and automatically pasted at your cursor via `/dev/uinput`.

---

## Key Features

- **Fast Speech-to-Text**: Groq `whisper-large-v3-turbo` with persistent HTTP session reuse.
- **AI Transcript Polishing**: Optional second pass (`qwen/qwen3.8-27b`, `openai/gpt-oss-120b`, or `openai/gpt-oss-20b`) with `<transcript>` prompt-injection framing and safe raw-transcript fallback.
- **Live Opus/Ogg Encoding + In-Memory Waveform**: Captures audio in a single `ffmpeg` process — writing upload-ready 24 kbps Opus/Ogg (or 32 kbps MP3 fallback) directly to disk while streaming raw PCM to memory for real-time HUD waveform levels, with zero post-recording conversion delay and no WAV file on disk.
- **Single-Key Toggle (`Tap Right Ctrl`)**: Filtered kernel `/dev/input` listener (`select.poll()`); holding `Right Ctrl` with another key still works as a normal Ctrl shortcut.
- **Private Runtime Paths & `0o600` Config**: Sockets and temporary WAV recordings live under `$XDG_RUNTIME_DIR/whisper-voice-typing/` (`0o700`), and `config.json` is written atomically with mode `0o600`.
- **Direct Auto-Paste & Wayland Clipboard**: Non-blocking background `wl-copy` + `/dev/uinput` `Ctrl+V` simulation.
- **Floating Dynamic Island HUD**: GTK 4 + `gtk4-layer-shell` + Cairo pill with live waveform sampling.
- **Native Wayland Dashboard (GTK 4 + Libadwaita)**: Voice notepad (newest first), recent history cards, and Settings view.
- **Single-Owner Autostart**: Managed by `whisper-voice-typing.service` (`systemd --user`, `graphical-session.target`) with clean `SIGTERM` shutdown.

---

## Installation

```bash
git clone https://github.com/rudra-coder-mc/linux_voice_groq.git
cd linux_voice_groq
./install.sh
```

> `./install.sh` checks/installs `ffmpeg`, `wl-clipboard`, `libpulse`/`pulseaudio-utils`, `libnotify`, `requests`, `dbus-python`, PyGObject, PyCairo, GTK 4, Libadwaita, and `gtk4-layer-shell` on Fedora, Ubuntu/Debian, and Arch.

## Groq API Key Setup

1. Create a free API key at [console.groq.com/keys](https://console.groq.com/keys).
2. Either paste it into **Settings** in the app, export `GROQ_API_KEY`, or store it in `~/Documents/groq api_key`.

## Usage & CLI

| Action | Shortcut / Command |
| :--- | :--- |
| **Start / stop dictation** | Tap **`Right Ctrl`** |
| **CLI toggle script** | `./toggle.sh` |
| **Open notepad / settings** | **`Alt + Space`** → `voice` → Enter, or `PYTHONPATH=src python3 -m whisper_typing --show` |
| **Check daemon status** | `PYTHONPATH=src python3 -m whisper_typing --status` |

## Service Management

```bash
systemctl --user status whisper-voice-typing.service
journalctl --user -u whisper-voice-typing.service -f
systemctl --user restart whisper-voice-typing.service
```

## Development & Tests

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -v
python3 -m compileall -q src tests
```

## Project Structure

```text
whisper-voice-typing/
├── pyproject.toml
├── LICENSE
├── install.sh
├── setup_shortcut.sh
├── toggle.sh
├── enable_autopaste.sh
├── packaging/
│   ├── desktop/            # .desktop entry templates
│   ├── systemd/            # systemd user service template
│   └── udev/99-uinput.rules
├── src/whisper_typing/
│   ├── cli.py              # argparse CLI client & launcher
│   ├── daemon.py           # GLib daemon orchestrator (SIGTERM-safe)
│   ├── recorder.py         # ffmpeg recorder & MP3/Opus compression
│   ├── groq_client.py      # Session-backed Whisper & LLM polish client
│   ├── uinput.py           # lazy /dev/uinput virtual keyboard
│   ├── notes.py            # timestamped note parsing & newest-first view
│   ├── models.py           # single source of truth for models & styles
│   ├── config.py           # XDG paths, 0o600 atomic JSON config & validation
│   ├── clipboard.py        # wl-copy (non-blocking) / xclip / sound / notify
│   ├── ipc.py              # framed UNIX socket server/client (0o600)
│   ├── subprocess_bridge.py# unified JSON-lines helper process manager
│   ├── evdev_listener.py   # filtered *kbd* Right Ctrl listener (select.poll)
│   ├── tray.py             # main-loop-safe StatusNotifierItem tray icon
│   ├── logging_setup.py    # rotating diagnostic logger & exception hooks
│   ├── assets/icons/       # custom tray/app SVG icons
│   └── ui/
│       ├── hud_common.py   # shared easing, Cairo, font & stdin JSON helpers
│       ├── hud.py          # GTK4 LayerShell Dynamic Island overlay
│       ├── dashboard.py    # GTK4 + Libadwaita notepad & settings UI
│       └── style.css       # extracted GTK stylesheet
└── tests/                  # stdlib unittest suite (also pytest-compatible)
```

## License

MIT License — see [LICENSE](LICENSE).
