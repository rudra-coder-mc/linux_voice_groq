#!/usr/bin/env python3
"""
Whisper Voice-to-Text Application for Linux (KDE Wayland / X11)
Powered by Groq's whisper-large-v3-turbo model.
"""

import os

# Clean up LD_LIBRARY_PATH if polluted by AppImage mount to prevent symbol lookup errors in system binaries like notify-send
if 'LD_LIBRARY_PATH' in os.environ:
    _cleaned = [p for p in os.environ['LD_LIBRARY_PATH'].split(':') if '/tmp/.mount_' not in p and p]
    if _cleaned:
        os.environ['LD_LIBRARY_PATH'] = ':'.join(_cleaned)
    else:
        os.environ.pop('LD_LIBRARY_PATH', None)
import sys
import json
import time
import signal
import socket
import struct
import fcntl
import logging
import collections
import threading
import subprocess
import requests
import tkinter as tk
import dbus
import dbus.service
import dbus.mainloop.glib
from gi.repository import GLib
from tkinter import ttk, messagebox, filedialog
from datetime import datetime

from diag_log import install_exception_hooks, log_startup, setup_logger, start_stderr_pump

LOG = logging.getLogger("whisper-voice-typing")
LOG_DIR = os.path.expanduser("~/.local/share/groq-whisper/logs")
LOG_FILE_NAME = "whisper.log"

CONFIG_DIR = os.path.expanduser("~/.config/groq-whisper")
CONFIG_FILE = os.path.join(CONFIG_DIR, "config.json")
SOCKET_PATH = "/tmp/groq_whisper_typing.sock"
AUDIO_TMP_PATH = "/tmp/groq_whisper_record.wav"
DEFAULT_NOTES_PATH = os.path.expanduser("~/Desktop/Voice_Notes.txt")
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
ENABLE_AUTOPASTE_SCRIPT = os.path.join(SCRIPT_DIR, "enable_autopaste.sh")

POSSIBLE_KEY_PATHS = [
    os.path.expanduser("~/Documents/groq api_key"),
    os.path.expanduser("~/groq_api_key"),
    os.path.expanduser("~/.groq_key"),
    os.path.expanduser("~/Documents/groq_key.txt"),
]

DEFAULT_CONFIG = {
    "groq_api_key": "",
    "model": "whisper-large-v3-turbo",
    "language": "",
    "auto_paste": True,
    "copy_to_clipboard": True,
    "save_to_notepad_file": True,
    "notepad_file_path": DEFAULT_NOTES_PATH,
    "sound_effects": True,
    "popup_notepad_on_transcribe": False,
    "compress_audio": True
}

def find_stored_api_key():
    env_key = os.environ.get("GROQ_API_KEY")
    if env_key and env_key.strip():
        return env_key.strip()

    for p in POSSIBLE_KEY_PATHS:
        if os.path.exists(p):
            try:
                with open(p, "r", encoding="utf-8") as f:
                    content = f.read().strip()
                    if content.startswith("gsk_") or len(content) > 20:
                        return content
            except Exception:
                pass
    return ""

def load_config():
    os.makedirs(CONFIG_DIR, exist_ok=True)
    cfg = dict(DEFAULT_CONFIG)

    if os.path.exists(CONFIG_FILE):
        try:
            with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                saved = json.load(f)
                cfg.update(saved)
        except Exception as e:
            print(f"Error loading config: {e}")

    if not cfg.get("groq_api_key"):
        found_key = find_stored_api_key()
        if found_key:
            cfg["groq_api_key"] = found_key
            save_config(cfg)
    return cfg

def save_config(cfg):
    os.makedirs(CONFIG_DIR, exist_ok=True)
    try:
        with open(CONFIG_FILE, "w", encoding="utf-8") as f:
            json.dump(cfg, f, indent=2)
    except Exception as e:
        print(f"Error saving config: {e}")

def play_sound(sound_name):
    cfg = load_config()
    if not cfg.get("sound_effects", True):
        return
    sounds = {
        "start": "/usr/share/sounds/freedesktop/stereo/audio-volume-change.oga",
        "stop": "/usr/share/sounds/freedesktop/stereo/bell.oga",
        "success": "/usr/share/sounds/freedesktop/stereo/complete.oga",
        "error": "/usr/share/sounds/freedesktop/stereo/dialog-warning.oga"
    }
    path = sounds.get(sound_name)
    if path and os.path.exists(path):
        try:
            subprocess.Popen(["paplay", path], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except Exception:
            pass

def copy_to_clipboard(text):
    errors = []
    for cmd in (["wl-copy"], ["xclip", "-selection", "clipboard"]):
        try:
            proc = subprocess.run(
                cmd,
                input=text.encode("utf-8"),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                timeout=3,
            )
            if proc.returncode == 0:
                return True
            err = (proc.stderr or b"").decode("utf-8", errors="ignore").strip()
            errors.append(f"{cmd[0]} rc={proc.returncode}" + (f": {err}" if err else ""))
        except FileNotFoundError:
            errors.append(f"{cmd[0]} not found")
        except Exception as e:
            errors.append(f"{cmd[0]} error: {e}")
    LOG.error("Clipboard copy failed: %s", "; ".join(errors))
    return False

def can_uinput():
    try:
        with open("/dev/uinput", "wb"):
            return True
    except Exception:
        return False

class VirtualKeyboard:
    """Persistent virtual hardware keyboard for zero-latency auto-paste."""
    def __init__(self):
        self.fd = None
        self.available = False
        self._init_device()

    def _init_device(self):
        if not can_uinput():
            self.available = False
            return
        try:
            EV_SYN = 0x00
            EV_KEY = 0x01
            KEY_LEFTCTRL = 29
            KEY_V = 47

            UI_SET_EVBIT = 0x40045564
            UI_SET_KEYBIT = 0x40045565
            UI_DEV_CREATE = 0x5501

            self.fd = os.open("/dev/uinput", os.O_WRONLY | os.O_NONBLOCK)
            fcntl.ioctl(self.fd, UI_SET_EVBIT, EV_KEY)
            fcntl.ioctl(self.fd, UI_SET_KEYBIT, KEY_LEFTCTRL)
            fcntl.ioctl(self.fd, UI_SET_KEYBIT, KEY_V)

            name = b"WhisperVirtualKeyboard\x00"
            name = name.ljust(80, b"\x00")
            dev_struct = struct.pack("80sHHHHi", name, 0x03, 0x01, 0x01, 1, 0)
            # struct uinput_user_dev is 80 (name) + 8 (input_id) + 4 (ff_effects_max) + 4*64*4 (abs arrays) = 1116 bytes
            dev_struct = dev_struct.ljust(1116, b"\x00")
            os.write(self.fd, dev_struct)
            fcntl.ioctl(self.fd, UI_DEV_CREATE)
            self.available = True
            LOG.info("Virtual keyboard device initialized successfully (/dev/uinput)")
        except Exception as e:
            LOG.warning("Virtual keyboard init error: %s", e)
            self.available = False
            self.fd = None

    def paste(self):
        if not self.available or self.fd is None:
            self._init_device()
            if not self.available or self.fd is None:
                return False
        try:
            EV_SYN = 0x00
            EV_KEY = 0x01
            SYN_REPORT = 0
            KEY_LEFTCTRL = 29
            KEY_V = 47

            def emit(code, val):
                ev = struct.pack("qqHHi", 0, 0, EV_KEY, code, val)
                syn = struct.pack("qqHHi", 0, 0, EV_SYN, SYN_REPORT, 0)
                os.write(self.fd, ev)
                os.write(self.fd, syn)

            # Wait briefly for Wayland clipboard to populate
            time.sleep(0.08)

            emit(KEY_LEFTCTRL, 1)
            time.sleep(0.03)
            emit(KEY_V, 1)
            time.sleep(0.04)
            emit(KEY_V, 0)
            time.sleep(0.03)
            emit(KEY_LEFTCTRL, 0)
            return True
        except Exception as e:
            LOG.error("Paste simulation error: %s", e)
            return False

virtual_keyboard = VirtualKeyboard()

def send_desktop_notification(title, body):
    try:
        subprocess.Popen([
            "notify-send",
            "-a", "Whisper Voice",
            "-i", "audio-input-microphone",
            "-t", "4000",
            title,
            body
        ])
    except Exception:
        pass


class AudioRecorder:
    def __init__(self):
        self.process = None
        self.is_recording = False
        self.start_time = 0
        self._stderr_lines = collections.deque(maxlen=30)

    def _drain_stderr(self, proc):
        try:
            for line in proc.stderr:
                line = line.strip()
                if line:
                    self._stderr_lines.append(line)
        except Exception:
            pass

    def start(self):
        if self.is_recording:
            return False
        if os.path.exists(AUDIO_TMP_PATH):
            try:
                os.remove(AUDIO_TMP_PATH)
            except Exception as exc:
                LOG.warning("Failed to remove old recording file %s: %s", AUDIO_TMP_PATH, exc)

        cmd = [
            "ffmpeg", "-y",
            "-f", "pulse",
            "-i", "default",
            "-ar", "16000",
            "-ac", "1",
            "-c:a", "pcm_s16le",
            AUDIO_TMP_PATH
        ]
        self._stderr_lines.clear()
        try:
            self.process = subprocess.Popen(
                cmd,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                text=True,
                bufsize=1,
            )
            threading.Thread(
                target=self._drain_stderr,
                args=(self.process,),
                name="ffmpeg-rec-stderr",
                daemon=True,
            ).start()
            time.sleep(0.06)
            rc = self.process.poll()
            if rc is not None:
                tail = " | ".join(list(self._stderr_lines)[-5:])
                LOG.error("ffmpeg failed to start recording (rc=%s): %s", rc, tail or "no stderr output")
                self.process = None
                self.is_recording = False
                return False
            self.is_recording = True
            self.start_time = time.time()
            return True
        except Exception as e:
            LOG.exception("Failed to start ffmpeg recorder: %s", e)
            self.is_recording = False
            return False

    def stop(self):
        if not self.is_recording or not self.process:
            return None, 0
        self.is_recording = False
        rc = None
        try:
            self.process.send_signal(signal.SIGINT)
            rc = self.process.wait(timeout=4)
        except Exception as exc:
            LOG.warning("ffmpeg did not exit cleanly on SIGINT (%s); killing", exc)
            try:
                self.process.kill()
                rc = self.process.wait(timeout=2)
            except Exception:
                pass
        self.process = None
        duration = time.time() - self.start_time
        size = os.path.getsize(AUDIO_TMP_PATH) if os.path.exists(AUDIO_TMP_PATH) else 0
        if size > 1000:
            return AUDIO_TMP_PATH, duration
        tail = " | ".join(list(self._stderr_lines)[-5:])
        LOG.warning("Recording stopped with usable audio missing (duration=%.2fs, size=%dB, rc=%s): %s", duration, size, rc, tail or "no stderr")
        return None, duration


def compress_audio(audio_path):
    """
    Compresses raw uncompressed audio (WAV) using FFmpeg before sending to Groq Whisper.
    Converts 16kHz raw PCM WAV into highly compressed 32kbps MP3 (or Opus/AAC),
    reducing the file payload from 1-2 MB down to ~80-150 KB (8x-10x smaller).
    This dramatically speeds up upload time and prevents network lag after recording.
    Falls back safely to the original file if compression fails.
    """
    if not audio_path or not os.path.exists(audio_path):
        return audio_path

    ext = os.path.splitext(audio_path)[1].lower()
    if ext in [".mp3", ".ogg", ".opus", ".m4a", ".webm"]:
        return audio_path

    base = os.path.splitext(audio_path)[0]
    out_mp3 = f"{base}_compressed.mp3"
    out_ogg = f"{base}_compressed.ogg"

    # Encoders to try: libmp3lame (MP3) or libopus (OGG)
    encoders = [
        (["ffmpeg", "-y", "-i", audio_path, "-c:a", "libmp3lame", "-b:a", "32k", "-ar", "16000", "-ac", "1", out_mp3], out_mp3),
        (["ffmpeg", "-y", "-i", audio_path, "-c:a", "libopus", "-b:a", "24k", "-application", "voip", "-ar", "16000", "-ac", "1", out_ogg], out_ogg),
    ]

    for cmd, out_file in encoders:
        try:
            if os.path.exists(out_file):
                try:
                    os.remove(out_file)
                except Exception:
                    pass
            t0 = time.time()
            res = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True, timeout=5)
            if res.returncode == 0 and os.path.exists(out_file) and os.path.getsize(out_file) > 200:
                orig_sz = os.path.getsize(audio_path)
                comp_sz = os.path.getsize(out_file)
                dt = (time.time() - t0) * 1000
                ratio = (orig_sz / comp_sz) if comp_sz > 0 else 1.0
                LOG.info("[FFmpeg Compression] %.1f KB -> %.1f KB (%.1fx smaller) in %.0fms", orig_sz / 1024, comp_sz / 1024, ratio, dt)
                return out_file
            err_tail = (res.stderr or "").strip().splitlines()[-3:]
            LOG.warning("[FFmpeg Compression] %s failed (rc=%s): %s", cmd[4], res.returncode, " | ".join(err_tail) or "no stderr")
        except Exception as e:
            LOG.warning("[FFmpeg Compression] Encoder error: %s", e)
            continue

    LOG.warning("[FFmpeg Compression] Compression failed, falling back to original audio.")
    return audio_path


def transcribe_audio_groq(audio_path, api_key, model="whisper-large-v3-turbo", language="", compress=True):
    if not api_key:
        return False, "Error: Groq API Key is not configured. Please open settings and add your API key."
    if not os.path.exists(audio_path):
        return False, "Error: Audio recording file not found."

    upload_file = compress_audio(audio_path) if compress else audio_path

    url = "https://api.groq.com/openai/v1/audio/transcriptions"
    headers = {
        "Authorization": f"Bearer {api_key.strip()}"
    }
    data = {
        "model": model or "whisper-large-v3-turbo",
        "response_format": "json",
        "temperature": "0"
    }
    if language:
        data["language"] = language.strip().lower()

    ext = os.path.splitext(upload_file)[1].lower()
    mime_map = {
        ".mp3": "audio/mpeg",
        ".ogg": "audio/ogg",
        ".opus": "audio/ogg",
        ".m4a": "audio/m4a",
        ".wav": "audio/wav",
        ".flac": "audio/flac",
        ".webm": "audio/webm",
    }
    mime_type = mime_map.get(ext, "application/octet-stream")

    try:
        with open(upload_file, "rb") as f:
            files = {"file": (os.path.basename(upload_file), f, mime_type)}
            resp = requests.post(url, headers=headers, data=data, files=files, timeout=30)

        if resp.status_code == 200:
            result = resp.json()
            text = result.get("text", "").strip()
            return True, text
        else:
            try:
                err_data = resp.json()
                msg = err_data.get("error", {}).get("message", resp.text)
            except Exception:
                msg = resp.text
            err_msg = f"Groq API Error ({resp.status_code}): {msg}"
            LOG.error("%s", err_msg)
            return False, err_msg
    except requests.exceptions.Timeout:
        LOG.error("Groq API request timed out after 30s")
        return False, "Error: Groq API request timed out."
    except Exception as e:
        LOG.exception("Error calling Groq API: %s", e)
        return False, f"Error calling Groq API: {str(e)}"
    finally:
        if upload_file != audio_path and os.path.exists(upload_file):
            try:
                os.remove(upload_file)
            except Exception:
                pass



class VoiceTraySNI(dbus.service.Object):
    """
    Native KDE Plasma / Freedesktop StatusNotifierItem for the system tray (bottom panel).
    Displays a voice dictation widget next to clipboard, audio, bluetooth, and wifi.
    """
    def __init__(self, bus, app):
        self.app = app
        self.bus = bus
        super().__init__(bus, '/StatusNotifierItem')

    @dbus.service.method('org.kde.StatusNotifierItem', in_signature='ii', out_signature='')
    def Activate(self, x, y):
        # Left click -> toggle recording
        self.app.root.after(0, self.app.toggle_recording)

    @dbus.service.method('org.kde.StatusNotifierItem', in_signature='ii', out_signature='')
    def SecondaryActivate(self, x, y):
        self.app.root.after(0, self.app.show_window)

    @dbus.service.method('org.kde.StatusNotifierItem', in_signature='ii', out_signature='')
    def ContextMenu(self, x, y):
        self.app.root.after(0, self.app.show_window)

    @dbus.service.signal('org.kde.StatusNotifierItem')
    def NewIcon(self):
        pass

    @dbus.service.signal('org.kde.StatusNotifierItem')
    def NewToolTip(self):
        pass

    @dbus.service.signal('org.kde.StatusNotifierItem', signature='s')
    def NewStatus(self, status):
        pass

    @dbus.service.method('org.freedesktop.DBus.Properties', in_signature='ss', out_signature='v')
    def Get(self, iface, prop):
        return self.GetAll(iface).get(prop, '')

    @dbus.service.method('org.freedesktop.DBus.Properties', in_signature='s', out_signature='a{sv}')
    def GetAll(self, iface):
        is_rec = getattr(self.app.recorder, 'is_recording', False)
        icon = 'media-record' if is_rec else 'audio-input-microphone'
        status = 'NeedsAttention' if is_rec else 'Active'
        tip_text = '🔴 Recording... (Tap Right Ctrl to stop)' if is_rec else '🎙️ Whisper Voice (Tap Right Ctrl to dictate)'
        return {
            'Category': 'ApplicationStatus',
            'Id': 'whisper-voice-typing',
            'Title': 'Voice Dictation',
            'Status': status,
            'IconName': icon,
            'OverlayIconName': '',
            'AttentionIconName': 'media-record',
            'AttentionMovieName': '',
            'IconThemePath': '',
            'ItemIsMenu': False,
            'ToolTip': dbus.Struct(
                (icon, dbus.Array([], signature='(iiay)'), 'Voice Dictation', tip_text),
                signature='sa(iiay)ss'
            )
        }

class FloatingHud:
    """
    Smooth Dynamic Island–style floating pill overlay powered by GTK 4 +
    gtk4-layer-shell (Wayland Overlay Layer) with Cairo animations and live
    microphone waveform reactivity. Never steals keyboard focus.
    """
    def __init__(self, root, on_click=None):
        import atexit
        self.root = root
        self.on_click = on_click
        self._proc = None
        self._lock = threading.Lock()
        self._script = os.path.join(SCRIPT_DIR, "hud_overlay.py")
        self._closed = False
        self._last_fail_time = 0.0
        self._respawn_backoff = 3.0
        self._ensure_proc()
        atexit.register(self.shutdown)

    def _ensure_proc(self):
        if self._closed or not os.path.isfile(self._script):
            return None
        with self._lock:
            if self._proc is not None and self._proc.poll() is None:
                return self._proc
            if self._last_fail_time and (time.monotonic() - self._last_fail_time) < self._respawn_backoff:
                return None
            try:
                proc = subprocess.Popen(
                    [sys.executable, self._script],
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    bufsize=1,
                )
                self._proc = proc
                LOG.info("[Whisper HUD] Launched hud_overlay.py (pid=%d)", proc.pid)
                start_stderr_pump(LOG, proc, "Whisper HUD")
                threading.Thread(target=self._read_events, args=(proc,), name="hud-events", daemon=True).start()
                return proc
            except Exception as exc:
                self._last_fail_time = time.monotonic()
                LOG.exception("[Whisper HUD] Failed to launch GTK4 overlay: %s", exc)
                self._proc = None
                return None

    def _read_events(self, proc):
        try:
            for line in proc.stdout:
                line = line.strip()
                if not line:
                    continue
                try:
                    msg = json.loads(line)
                except Exception:
                    continue
                ev = msg.get("event")
                if ev == "ready":
                    self._last_fail_time = 0.0
                    LOG.info("[Whisper HUD] Overlay ready (pid=%d)", proc.pid)
                elif ev == "click" and self.on_click:
                    self.root.after(0, self.on_click)
        except Exception as exc:
            LOG.warning("[Whisper HUD] Event reader error: %s", exc)
        rc = proc.wait()
        with self._lock:
            if self._proc is proc:
                self._proc = None
            if not self._closed:
                if rc != 0:
                    self._last_fail_time = time.monotonic()
                LOG.warning("[Whisper HUD] Overlay exited unexpectedly (pid=%d, rc=%s)", proc.pid, rc)

    def _send(self, payload):
        proc = self._ensure_proc()
        if not proc or not proc.stdin:
            return False
        data = json.dumps(payload) + "\n"
        with self._lock:
            try:
                proc.stdin.write(data)
                proc.stdin.flush()
                return True
            except Exception:
                self._proc = None
                return False

    def show_recording(self, elapsed_sec=0):
        self._send({"cmd": "recording", "elapsed": float(elapsed_sec)})

    def show_transcribing(self):
        self._send({"cmd": "transcribing"})

    def show_success(self, snippet, auto_pasted=False):
        self._send({
            "cmd": "success",
            "text": snippet or "",
            "auto_pasted": bool(auto_pasted),
            "duration_ms": 3000,
        })

    def show_error(self, err_msg):
        self._send({
            "cmd": "error",
            "text": err_msg or "Error",
            "duration_ms": 4500,
        })

    def hide(self):
        self._send({"cmd": "hide"})

    def shutdown(self):
        self._closed = True
        with self._lock:
            proc = self._proc
            self._proc = None
        if proc and proc.poll() is None:
            try:
                if proc.stdin:
                    proc.stdin.write('{"cmd":"quit"}\n')
                    proc.stdin.flush()
                proc.wait(timeout=0.8)
            except Exception:
                try:
                    proc.terminate()
                except Exception:
                    pass


class VoiceTypingApp:
    def __init__(self, root, start_minimized=False):
        self.root = root
        self.root.title("Whisper Voice Typing & Notepad (Groq Turbo)")
        self.root.geometry("840x660")
        self.root.minsize(700, 520)

        # Style colors (modern dark theme)
        self.bg_color = "#1e1e2e"
        self.fg_color = "#cdd6f4"
        self.accent_color = "#89b4fa"
        self.surface_color = "#313244"
        self.root.configure(bg=self.bg_color)

        self.config = load_config()
        self.recorder = AudioRecorder()
        self.hud = FloatingHud(self.root, on_click=self.toggle_recording)

        self.timer_after_id = None
        self.root.bind("<F9>", lambda e: self.toggle_recording())
        self.root.bind("<Control-space>", lambda e: self.toggle_recording())

        self._build_ui()
        self._start_socket_server()
        self._start_keyboard_listener()
        self._start_tray_icon()

        if start_minimized:
            self.root.withdraw()
        else:
            self.root.deiconify()

        self.root.protocol("WM_DELETE_WINDOW", self.on_close)

    def _build_ui(self):
        main_frame = tk.Frame(self.root, bg=self.bg_color)
        main_frame.pack(fill="both", expand=True, padx=16, pady=16)

        # Header Bar
        header = tk.Frame(main_frame, bg=self.bg_color)
        header.pack(fill="x", pady=(0, 12))

        title_lbl = tk.Label(
            header,
            text="🎙️ Whisper Voice-to-Text & Notepad",
            font=("Sans", 16, "bold"),
            bg=self.bg_color,
            fg="#89b4fa"
        )
        title_lbl.pack(side="left")

        self.shortcut_lbl = tk.Label(
            header,
            text="🎙️ Tap Right Ctrl (Click to Record)",
            font=("Sans", 9, "bold"),
            bg="#45475a",
            fg="#cdd6f4",
            padx=12,
            pady=5,
            cursor="hand2",
            relief="groove"
        )
        self.shortcut_lbl.pack(side="right")
        self.shortcut_lbl.bind("<Button-1>", lambda e: self.toggle_recording())
        self.shortcut_lbl.bind("<Enter>", lambda e: self.shortcut_lbl.config(bg="#585b70"))
        self.shortcut_lbl.bind("<Leave>", lambda e: self.shortcut_lbl.config(
            bg="#fab387" if self.recorder.is_recording else "#45475a",
            fg="#11111b" if self.recorder.is_recording else "#cdd6f4"
        ))

        # Control Bar
        control_bar = tk.Frame(main_frame, bg="#181825", padx=12, pady=10)
        control_bar.pack(fill="x", pady=(0, 12))

        self.record_btn = tk.Button(
            control_bar,
            text="🔴 Start Recording (Right Ctrl)",
            font=("Sans", 10, "bold"),
            bg="#f38ba8",
            fg="#11111b",
            activebackground="#eba0ac",
            relief="flat",
            padx=14,
            pady=6,
            cursor="hand2",
            command=self.toggle_recording
        )
        self.record_btn.pack(side="left")

        key_configured = bool(self.config.get("groq_api_key", "").strip())
        initial_status = "Ready. Press Right Ctrl anywhere to dictate." if key_configured else "⚠️ Please enter your Groq API key in Settings."
        initial_fg = "#a6adc8" if key_configured else "#f38ba8"

        self.status_label = tk.Label(
            control_bar,
            text=initial_status,
            font=("Sans", 10),
            bg="#181825",
            fg=initial_fg
        )
        self.status_label.pack(side="left", padx=14)

        btn_box = tk.Frame(control_bar, bg="#181825")
        btn_box.pack(side="right")

        copy_btn = tk.Button(
            btn_box,
            text="📋 Copy All",
            font=("Sans", 9),
            bg=self.surface_color,
            fg=self.fg_color,
            relief="flat",
            padx=10,
            pady=4,
            command=self.copy_all_text
        )
        copy_btn.pack(side="left", padx=3)

        open_ext_btn = tk.Button(
            btn_box,
            text="↗️ Open in Editor",
            font=("Sans", 9),
            bg=self.surface_color,
            fg=self.fg_color,
            relief="flat",
            padx=10,
            pady=4,
            command=self.open_in_external_editor
        )
        open_ext_btn.pack(side="left", padx=3)

        save_btn = tk.Button(
            btn_box,
            text="💾 Save As...",
            font=("Sans", 9),
            bg=self.surface_color,
            fg=self.fg_color,
            relief="flat",
            padx=10,
            pady=4,
            command=self.save_text_file
        )
        save_btn.pack(side="left", padx=3)

        clear_btn = tk.Button(
            btn_box,
            text="🗑️ Clear",
            font=("Sans", 9),
            bg=self.surface_color,
            fg=self.fg_color,
            relief="flat",
            padx=10,
            pady=4,
            command=self.clear_text
        )
        clear_btn.pack(side="left", padx=3)

        # Notebook
        style = ttk.Style()
        style.theme_use("default")
        style.configure("TNotebook", background=self.bg_color, borderwidth=0)
        style.configure("TNotebook.Tab", background="#313244", foreground="#cdd6f4", padding=[14, 6], font=("Sans", 10))
        style.map("TNotebook.Tab", background=[("selected", "#89b4fa")], foreground=[("selected", "#11111b")])

        self.notebook = ttk.Notebook(main_frame)
        self.notebook.pack(fill="both", expand=True)

        # Tab 1: Voice Notepad
        notepad_tab = tk.Frame(self.notebook, bg=self.bg_color)
        self.notebook.add(notepad_tab, text="📝 Voice Notepad")

        self.text_area = tk.Text(
            notepad_tab,
            wrap="word",
            font=("Monospace", 11),
            bg="#11111b",
            fg="#cdd6f4",
            insertbackground="#89b4fa",
            selectbackground="#45475a",
            padx=14,
            pady=14,
            relief="flat"
        )
        scroll = tk.Scrollbar(notepad_tab, command=self.text_area.yview)
        self.text_area.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.text_area.pack(fill="both", expand=True)

        notes_path = self.config.get("notepad_file_path", DEFAULT_NOTES_PATH)
        if os.path.exists(notes_path):
            try:
                with open(notes_path, "r", encoding="utf-8") as f:
                    content = f.read()
                    if content:
                        self.text_area.insert("1.0", content)
            except Exception:
                pass

        # Tab 2: Settings
        settings_tab = tk.Frame(self.notebook, bg=self.bg_color, padx=16, pady=16)
        self.notebook.add(settings_tab, text="⚙️ Settings")

        self._build_settings_tab(settings_tab)

    def _build_settings_tab(self, parent):
        # Groq API Key
        key_frame = tk.LabelFrame(
            parent,
            text=" Groq API Configuration ",
            bg=self.bg_color,
            fg="#89b4fa",
            font=("Sans", 10, "bold"),
            padx=12,
            pady=10
        )
        key_frame.pack(fill="x", pady=(0, 12))

        lbl = tk.Label(
            key_frame,
            text="Groq API Key (starts with gsk_):",
            bg=self.bg_color,
            fg=self.fg_color,
            font=("Sans", 9)
        )
        lbl.pack(anchor="w")

        key_input_box = tk.Frame(key_frame, bg=self.bg_color)
        key_input_box.pack(fill="x", pady=6)

        self.api_key_var = tk.StringVar(value=self.config.get("groq_api_key", ""))
        self.api_key_entry = tk.Entry(
            key_input_box,
            textvariable=self.api_key_var,
            show="•",
            font=("Monospace", 10),
            bg="#11111b",
            fg="#cdd6f4",
            insertbackground="#89b4fa",
            relief="flat",
            highlightthickness=1,
            highlightbackground="#45475a"
        )
        self.api_key_entry.pack(side="left", fill="x", expand=True, ipady=4, padx=(0, 8))
        self.api_key_entry.bind("<KeyRelease>", lambda e: self._auto_save_settings())
        self.api_key_entry.bind("<FocusOut>", lambda e: self._auto_save_settings())

        self.show_key_var = tk.BooleanVar(value=False)
        def toggle_key_show():
            self.api_key_entry.config(show="" if self.show_key_var.get() else "•")

        chk_show = tk.Checkbutton(
            key_input_box,
            text="Show",
            variable=self.show_key_var,
            command=toggle_key_show,
            bg=self.bg_color,
            fg=self.fg_color,
            selectcolor="#11111b",
            activebackground=self.bg_color,
            activeforeground=self.fg_color
        )
        chk_show.pack(side="left", padx=(0, 8))

        test_key_btn = tk.Button(
            key_input_box,
            text="🔍 Test Key",
            font=("Sans", 9, "bold"),
            bg="#89b4fa",
            fg="#11111b",
            relief="flat",
            padx=10,
            command=self.test_api_key
        )
        test_key_btn.pack(side="left")

        # Model & Language
        model_frame = tk.Frame(key_frame, bg=self.bg_color)
        model_frame.pack(fill="x", pady=(8, 0))

        tk.Label(model_frame, text="Model:", bg=self.bg_color, fg=self.fg_color, font=("Sans", 9)).grid(row=0, column=0, sticky="w", padx=(0, 8))
        self.model_var = tk.StringVar(value=self.config.get("model", "whisper-large-v3-turbo"))
        model_cb = ttk.Combobox(
            model_frame,
            textvariable=self.model_var,
            values=["whisper-large-v3-turbo", "whisper-large-v3", "distil-whisper-large-v3-en"],
            state="readonly",
            width=28
        )
        model_cb.grid(row=0, column=1, sticky="w", padx=(0, 20))
        model_cb.bind("<<ComboboxSelected>>", lambda e: self._auto_save_settings())

        tk.Label(model_frame, text="Language Code (blank = auto):", bg=self.bg_color, fg=self.fg_color, font=("Sans", 9)).grid(row=0, column=2, sticky="w", padx=(0, 8))
        self.lang_var = tk.StringVar(value=self.config.get("language", ""))
        lang_entry = tk.Entry(model_frame, textvariable=self.lang_var, width=8, bg="#11111b", fg="#cdd6f4", insertbackground="#89b4fa")
        lang_entry.grid(row=0, column=3, sticky="w")
        lang_entry.bind("<KeyRelease>", lambda e: self._auto_save_settings())

        # Automation Preferences
        pref_frame = tk.LabelFrame(
            parent,
            text=" Behavior & Automation ",
            bg=self.bg_color,
            fg="#89b4fa",
            font=("Sans", 10, "bold"),
            padx=12,
            pady=10
        )
        pref_frame.pack(fill="x", pady=(0, 12))

        self.auto_paste_var = tk.BooleanVar(value=self.config.get("auto_paste", True))
        tk.Checkbutton(
            pref_frame,
            text="Simulate paste (Ctrl+V) automatically on second click into active window",
            variable=self.auto_paste_var,
            command=self._auto_save_settings,
            font=("Sans", 10, "bold"),
            bg=self.bg_color,
            fg="#a6e3a1",
            selectcolor="#11111b",
            activebackground=self.bg_color,
            activeforeground="#a6e3a1"
        ).pack(anchor="w", pady=2)

        self.copy_clip_var = tk.BooleanVar(value=self.config.get("copy_to_clipboard", True))
        tk.Checkbutton(
            pref_frame,
            text="Copy transcription immediately to Wayland clipboard (wl-copy)",
            variable=self.copy_clip_var,
            command=self._auto_save_settings,
            bg=self.bg_color,
            fg=self.fg_color,
            selectcolor="#11111b",
            activebackground=self.bg_color,
            activeforeground=self.fg_color
        ).pack(anchor="w", pady=2)

        self.save_notes_var = tk.BooleanVar(value=self.config.get("save_to_notepad_file", True))
        tk.Checkbutton(
            pref_frame,
            text=f"Append all speech transcriptions to Desktop notes file ({DEFAULT_NOTES_PATH})",
            variable=self.save_notes_var,
            command=self._auto_save_settings,
            bg=self.bg_color,
            fg=self.fg_color,
            selectcolor="#11111b",
            activebackground=self.bg_color,
            activeforeground=self.fg_color
        ).pack(anchor="w", pady=2)

        self.popup_notepad_var = tk.BooleanVar(value=self.config.get("popup_notepad_on_transcribe", False))
        tk.Checkbutton(
            pref_frame,
            text="Pop up Voice Notepad window automatically on every transcription",
            variable=self.popup_notepad_var,
            command=self._auto_save_settings,
            bg=self.bg_color,
            fg=self.fg_color,
            selectcolor="#11111b",
            activebackground=self.bg_color,
            activeforeground=self.fg_color
        ).pack(anchor="w", pady=2)

        self.sounds_var = tk.BooleanVar(value=self.config.get("sound_effects", True))
        tk.Checkbutton(
            pref_frame,
            text="Play audio sound feedback when starting/stopping recording",
            variable=self.sounds_var,
            command=self._auto_save_settings,
            bg=self.bg_color,
            fg=self.fg_color,
            selectcolor="#11111b",
            activebackground=self.bg_color,
            activeforeground=self.fg_color
        ).pack(anchor="w", pady=2)

        self.compress_audio_var = tk.BooleanVar(value=self.config.get("compress_audio", True))
        tk.Checkbutton(
            pref_frame,
            text="⚡ Fast Upload: Compress audio with FFmpeg before sending (8x-10x smaller file)",
            variable=self.compress_audio_var,
            command=self._auto_save_settings,
            font=("Sans", 10, "bold"),
            bg=self.bg_color,
            fg="#89b4fa",
            selectcolor="#11111b",
            activebackground=self.bg_color,
            activeforeground="#89b4fa"
        ).pack(anchor="w", pady=2)

        # Status & Permissions Info
        diag_frame = tk.LabelFrame(
            parent,
            text=" Direct Auto-Paste Permission Status ",
            bg=self.bg_color,
            fg="#89b4fa",
            font=("Sans", 10, "bold"),
            padx=12,
            pady=10
        )
        diag_frame.pack(fill="x", pady=(0, 12))

        self.uinput_status_lbl = tk.Label(diag_frame, text="", font=("Sans", 10, "bold"), bg=self.bg_color)
        self.uinput_status_lbl.pack(anchor="w", pady=(0, 6))

        self.btn_enable_autopaste = tk.Button(
            diag_frame,
            text="🚀 Enable Direct Auto-Paste (1-Time Setup)",
            font=("Sans", 10, "bold"),
            bg="#89b4fa",
            fg="#11111b",
            relief="flat",
            padx=12,
            pady=6,
            command=self.open_enable_autopaste_terminal
        )
        self.btn_enable_autopaste.pack(anchor="w", pady=(2, 6))

        self._refresh_diag_status()

    def _refresh_diag_status(self):
        uinput_ok = can_uinput()
        if uinput_ok:
            self.uinput_status_lbl.config(
                text="✅ Direct Auto-Paste is ACTIVE! (Pressing Right Ctrl to stop will directly paste into your open input)",
                fg="#a6e3a1"
            )
            self.btn_enable_autopaste.pack_forget()
        else:
            self.uinput_status_lbl.config(
                text="⚠️ Direct Auto-Paste requires a 1-time permission grant on Linux.\nClick the button below to enable it (so you don't need to press Ctrl+V):",
                fg="#fab387"
            )
            self.btn_enable_autopaste.pack(anchor="w", pady=(2, 6))

    def open_enable_autopaste_terminal(self):
        # Open in Konsole or ghostty or terminal
        term_cmd = None
        for term in ["konsole", "ghostty", "kitty", "xterm"]:
            if subprocess.run(["which", term], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0:
                term_cmd = term
                break
        
        if term_cmd == "konsole":
            cmd = ["konsole", "-e", "bash", ENABLE_AUTOPASTE_SCRIPT]
        elif term_cmd in ["ghostty", "kitty"]:
            cmd = [term_cmd, "-e", "bash", ENABLE_AUTOPASTE_SCRIPT]
        else:
            cmd = ["x-terminal-emulator", "-e", ENABLE_AUTOPASTE_SCRIPT]

        try:
            subprocess.Popen(cmd)
            # Recheck status after brief delay
            self.root.after(4000, self._refresh_diag_status)
        except Exception as e:
            messagebox.showerror("Error", f"Failed to launch terminal: {e}")

    def _auto_save_settings(self):
        self.config["groq_api_key"] = self.api_key_var.get().strip()
        self.config["model"] = self.model_var.get().strip()
        self.config["language"] = self.lang_var.get().strip()
        self.config["copy_to_clipboard"] = self.copy_clip_var.get()
        self.config["auto_paste"] = self.auto_paste_var.get()
        self.config["save_to_notepad_file"] = self.save_notes_var.get()
        self.config["popup_notepad_on_transcribe"] = self.popup_notepad_var.get()
        self.config["sound_effects"] = self.sounds_var.get()
        self.config["compress_audio"] = self.compress_audio_var.get()
        save_config(self.config)

    def save_settings(self):
        self._auto_save_settings()
        if self.config.get("groq_api_key"):
            self.status_label.config(text="Ready. Press Right Ctrl anywhere to dictate.", fg="#a6adc8")
        messagebox.showinfo("Saved", "Settings saved successfully!")

    def test_api_key(self):
        key = self.api_key_var.get().strip()
        if not key:
            messagebox.showwarning("Missing Key", "Please enter a Groq API Key first.")
            return

        def _test():
            try:
                resp = requests.get(
                    "https://api.groq.com/openai/v1/models",
                    headers={"Authorization": f"Bearer {key}"},
                    timeout=10
                )
                if resp.status_code == 200:
                    self.config["groq_api_key"] = key
                    save_config(self.config)
                    def update_success():
                        self.status_label.config(text="Ready. Press Right Ctrl anywhere to dictate.", fg="#a6e3a1")
                        messagebox.showinfo("API Key Valid", "✅ Groq API Key is valid, connected, and saved successfully!")
                    self.root.after(0, update_success)
                else:
                    self.root.after(0, lambda: messagebox.showerror("API Key Error", f"❌ Failed: {resp.text}"))
            except Exception as e:
                self.root.after(0, lambda: messagebox.showerror("Connection Error", f"Error connecting to Groq: {e}"))

        threading.Thread(target=_test, daemon=True).start()

    def toggle_recording(self):
        if self.recorder.is_recording:
            self.stop_recording()
        else:
            self.start_recording()

    def start_recording(self):
        self.config = load_config()
        key = self.config.get("groq_api_key", "").strip()
        if not key:
            self.show_window()
            self.notebook.select(1)
            self.status_label.config(text="⚠️ Please enter your Groq API key in Settings.", fg="#f38ba8")
            self.hud.show_error("Please set your Groq API Key in Settings")
            return

        self.status_label.config(text="Ready. Press Right Ctrl anywhere to dictate.", fg="#a6adc8")

        if self.recorder.start():
            play_sound("start")
            self.record_btn.config(
                text="⏹️ Stop Recording (Right Ctrl)",
                bg="#fab387"
            )
            self.shortcut_lbl.config(
                text="⏹️ Recording... (Click to Stop)",
                bg="#fab387",
                fg="#11111b"
            )
            self.status_label.config(text="🔴 Recording... Speak into your microphone.", fg="#f38ba8")
            self._update_timer()
            self.hud.show_recording(0)
            self.update_tray_icon()
        else:
            self.status_label.config(text="⚠️ Could not start microphone recording (check audio device).", fg="#f38ba8")
            self.hud.show_error("Microphone recording failed")

    def _update_timer(self):
        if self.recorder.is_recording:
            elapsed = time.time() - self.recorder.start_time
            self.hud.show_recording(elapsed)
            mins = int(elapsed) // 60
            secs = int(elapsed) % 60
            self.status_label.config(text=f"🔴 Recording... ({mins:02d}:{secs:02d})", fg="#f38ba8")
            self.timer_after_id = self.root.after(1000, self._update_timer)

    def stop_recording(self):
        if self.timer_after_id:
            self.root.after_cancel(self.timer_after_id)
            self.timer_after_id = None

        play_sound("stop")
        self.record_btn.config(
            text="🔴 Start Recording (Right Ctrl)",
            bg="#f38ba8"
        )
        self.shortcut_lbl.config(
            text="🎙️ Tap Right Ctrl (Click to Record)",
            bg="#45475a",
            fg="#cdd6f4"
        )
        self.status_label.config(text="⚡ Compressing & Transcribing with Groq...", fg="#f9e2af")
        self.hud.show_transcribing()
        self.update_tray_icon()

        audio_file, duration = self.recorder.stop()
        if not audio_file:
            self.status_label.config(text="⚠️ Recording was too short or empty.", fg="#fab387")
            self.hud.show_error("Recording too short")
            return

        threading.Thread(target=self._process_transcription, args=(audio_file,), daemon=True).start()

    def _process_transcription(self, audio_file):
        api_key = self.config.get("groq_api_key", "").strip()
        model = self.config.get("model", "whisper-large-v3-turbo")
        lang = self.config.get("language", "")
        compress = self.config.get("compress_audio", True)

        try:
            success, text = transcribe_audio_groq(audio_file, api_key, model, lang, compress=compress)
        except Exception as e:
            success, text = False, f"Error transcribing audio: {e}"
        self.root.after(0, lambda: self._on_transcription_complete(success, text))

    def _on_transcription_complete(self, success, text):
        if not success:
            play_sound("error")
            self.status_label.config(text=text, fg="#f38ba8")
            self.hud.show_error(text)
            send_desktop_notification("Whisper Transcription Failed", text)
            return

        text = text.strip()
        if not text:
            self.status_label.config(text="No speech detected.", fg="#a6adc8")
            self.hud.show_success("", False)
            return

        play_sound("success")

        # 1. Copy to clipboard
        if self.config.get("copy_to_clipboard", True):
            copy_to_clipboard(text)

        # 2. Attempt auto-paste into active input
        pasted = False
        if self.config.get("auto_paste", True):
            pasted = virtual_keyboard.paste()

        if pasted:
            self.status_label.config(text="✅ Transcribed and pasted into active window!", fg="#a6e3a1")
            self.hud.show_success(text, auto_pasted=True)
        else:
            self.status_label.config(text="✅ Transcribed & copied to clipboard! (Hit Ctrl+V)", fg="#a6e3a1")
            self.hud.show_success(text, auto_pasted=False)

        # 3. Add to Voice Notepad
        timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        note_entry = f"[{timestamp}]\n{text}\n\n"
        self.text_area.insert("end", note_entry)
        self.text_area.see("end")

        # 4. Save to Desktop file
        if self.config.get("save_to_notepad_file", True):
            notes_path = self.config.get("notepad_file_path", DEFAULT_NOTES_PATH)
            try:
                with open(notes_path, "a", encoding="utf-8") as f:
                    f.write(note_entry)
            except Exception as e:
                print(f"Error appending to notes file: {e}")

        # 5. Pop up Notepad if enabled
        if self.config.get("popup_notepad_on_transcribe", False):
            self.show_window()

        summary = text if len(text) <= 120 else (text[:117] + "...")
        notif_title = "Voice Dictation (Pasted)" if pasted else "Voice Dictation (Copied)"
        send_desktop_notification(notif_title, summary)

    def copy_all_text(self):
        content = self.text_area.get("1.0", "end-1c")
        if content:
            copy_to_clipboard(content)
            messagebox.showinfo("Copied", "All Notepad content copied to clipboard!")

    def open_in_external_editor(self):
        notes_path = self.config.get("notepad_file_path", DEFAULT_NOTES_PATH)
        if not os.path.exists(notes_path):
            try:
                content = self.text_area.get("1.0", "end-1c")
                with open(notes_path, "w", encoding="utf-8") as f:
                    f.write(content)
            except Exception:
                pass
        try:
            subprocess.Popen(["xdg-open", notes_path], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except Exception as e:
            messagebox.showerror("Error", f"Failed to open editor: {e}")

    def clear_text(self):
        if messagebox.askyesno("Clear Notepad", "Are you sure you want to clear the Notepad text?"):
            self.text_area.delete("1.0", "end")

    def save_text_file(self):
        content = self.text_area.get("1.0", "end-1c")
        path = filedialog.asksaveasfilename(
            defaultextension=".txt",
            filetypes=[("Text files", "*.txt"), ("All files", "*.*")],
            initialfile="Voice_Notes.txt"
        )
        if path:
            try:
                with open(path, "w", encoding="utf-8") as f:
                    f.write(content)
                messagebox.showinfo("Saved", f"Saved to {path}")
            except Exception as e:
                messagebox.showerror("Save Error", str(e))

    def _start_socket_server(self):
        if os.path.exists(SOCKET_PATH):
            try:
                os.remove(SOCKET_PATH)
            except Exception:
                pass

        def server_loop():
            try:
                sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                sock.bind(SOCKET_PATH)
                sock.listen(5)
                while True:
                    conn, _ = sock.accept()
                    data = conn.recv(1024).decode("utf-8").strip()
                    if data == "TOGGLE":
                        self.root.after(0, self.toggle_recording)
                        conn.sendall(b"OK\n")
                    elif data == "SHOW":
                        self.root.after(0, self.show_window)
                        conn.sendall(b"OK\n")
                    elif data == "PING":
                        conn.sendall(b"PONG\n")
                    conn.close()
            except Exception as e:
                LOG.error("Socket server error: %s", e)

        threading.Thread(target=server_loop, name="whisper-ipc", daemon=True).start()

    def _start_keyboard_listener(self):
        """
        Direct kernel evdev listener for single-click Right Ctrl.
        Allows instantaneous single-key dictation toggle with 0ms latency.
        Both Alt keys are excluded so normal shortcuts and menu bars are unaffected,
        and holding Right Ctrl with another key still works as a normal Ctrl shortcut.
        """
        import glob
        import select
        import struct

        EVENT_FORMAT = 'llHHi'
        EVENT_SIZE = struct.calcsize(EVENT_FORMAT)
        EV_KEY = 1
        KEY_RIGHTCTRL = 97
        TOGGLE_KEYS = {KEY_RIGHTCTRL}

        def listener_loop():
            last_toggle_time = 0.0
            active_key = None
            key_down = False
            key_down_time = 0.0
            other_pressed = False

            last_no_dev_log = 0.0
            last_no_fd_log = 0.0
            while True:
                dev_paths = set()
                for pattern in ['/dev/input/by-id/*kbd*', '/dev/input/by-path/*kbd*']:
                    for p in glob.glob(pattern):
                        try:
                            dev_paths.add(os.path.realpath(p))
                        except Exception:
                            pass

                if not dev_paths:
                    now = time.monotonic()
                    if now - last_no_dev_log > 60.0:
                        LOG.warning("[evdev] No keyboard devices found under /dev/input/by-{id,path}")
                        last_no_dev_log = now
                    time.sleep(2.0)
                    continue

                poller = select.poll()
                open_fds = {}
                open_errors = []
                for p in dev_paths:
                    try:
                        fd = os.open(p, os.O_RDONLY | os.O_NONBLOCK)
                        poller.register(fd, select.POLLIN | select.POLLERR | select.POLLHUP)
                        open_fds[fd] = p
                    except Exception as exc:
                        open_errors.append(f"{p}: {exc}")

                if not open_fds:
                    now = time.monotonic()
                    if now - last_no_fd_log > 60.0:
                        LOG.warning("[evdev] Unable to open any keyboard device: %s", "; ".join(open_errors))
                        last_no_fd_log = now
                    time.sleep(2.0)
                    continue

                try:
                    while True:
                        events = poller.poll(1000)
                        need_rescan = False
                        for fd, revents in events:
                            if revents & (select.POLLERR | select.POLLHUP):
                                need_rescan = True
                                break
                            if revents & select.POLLIN:
                                try:
                                    data = os.read(fd, EVENT_SIZE * 16)
                                    offset = 0
                                    while offset + EVENT_SIZE <= len(data):
                                        sec, usec, ev_type, code, val = struct.unpack_from(EVENT_FORMAT, data, offset)
                                        offset += EVENT_SIZE
                                        if ev_type == EV_KEY:
                                            if code in TOGGLE_KEYS:
                                                if val == 1:  # Toggle Key Pressed Down
                                                    active_key = code
                                                    key_down = True
                                                    key_down_time = time.time()
                                                    other_pressed = False
                                                elif val == 0:  # Toggle Key Released Up
                                                    if key_down and code == active_key:
                                                        key_down = False
                                                        now = time.time()
                                                        # Pure single click: released within 450ms and no other key pressed while held
                                                        if not other_pressed and (now - key_down_time < 0.45):
                                                            if now - last_toggle_time > 0.3:
                                                                last_toggle_time = now
                                                                self.root.after(0, self.toggle_recording)
                                            elif key_down and val == 1:
                                                # Another key pressed while Right Ctrl is held (normal Ctrl shortcut)
                                                other_pressed = True
                                except Exception:
                                    need_rescan = True
                                    break
                        if need_rescan:
                            break
                except Exception:
                    pass
                finally:
                    for fd in list(open_fds.keys()):
                        try:
                            poller.unregister(fd)
                            os.close(fd)
                        except Exception:
                            pass
                    time.sleep(1.0)

        threading.Thread(target=listener_loop, daemon=True).start()


    def update_tray_icon(self):
        if hasattr(self, 'tray_sni') and self.tray_sni:
            try:
                self.tray_sni.NewIcon()
                self.tray_sni.NewToolTip()
                is_rec = getattr(self.recorder, 'is_recording', False)
                self.tray_sni.NewStatus('NeedsAttention' if is_rec else 'Active')
            except Exception:
                pass

    def _start_tray_icon(self):
        def tray_thread():
            import dbus
            import dbus.service
            import dbus.mainloop.glib
            from gi.repository import GLib

            try:
                dbus.mainloop.glib.DBusGMainLoop(set_as_default=True)
                bus = dbus.SessionBus()
                service_name = f'org.kde.StatusNotifierItem-{os.getpid()}-1'
                bus_name = dbus.service.BusName(service_name, bus)
                self.tray_sni = VoiceTraySNI(bus, self)
            except Exception as e:
                LOG.error("[Whisper Tray] D-Bus setup error: %s", e)
                return

            max_attempts = 6
            for attempt in range(1, max_attempts + 1):
                try:
                    watcher = bus.get_object('org.kde.StatusNotifierWatcher', '/StatusNotifierWatcher')
                    watcher_iface = dbus.Interface(watcher, 'org.kde.StatusNotifierWatcher')
                    watcher_iface.RegisterStatusNotifierItem(service_name)
                    LOG.info("[Whisper Tray] Registered %s with KDE StatusNotifierWatcher", service_name)
                    break
                except Exception as e:
                    if attempt < max_attempts:
                        delay = min(2 * attempt, 10)
                        LOG.warning(
                            "[Whisper Tray] Registration attempt %d/%d failed (%s); retrying in %ds",
                            attempt,
                            max_attempts,
                            e,
                            delay,
                        )
                        time.sleep(delay)
                    else:
                        LOG.error("[Whisper Tray] Registration failed after %d attempts: %s", max_attempts, e)

            try:
                loop = GLib.MainLoop()
                loop.run()
            except Exception as e:
                LOG.error("[Whisper Tray] GLib main loop error: %s", e)

        threading.Thread(target=tray_thread, name="whisper-tray", daemon=True).start()

    def show_window(self):
        self.root.deiconify()
        self.root.lift()
        self.root.attributes("-topmost", True)
        self.root.after_idle(lambda: self.root.attributes("-topmost", False))
        self.root.focus_force()

    def on_close(self):
        self.root.withdraw()


def send_socket_command(cmd):
    if not os.path.exists(SOCKET_PATH):
        return False
    try:
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(2.0)
        s.connect(SOCKET_PATH)
        s.sendall(f"{cmd}\n".encode("utf-8"))
        res = s.recv(1024)
        s.close()
        return True
    except Exception:
        return False


def main():
    if "--toggle" in sys.argv:
        if send_socket_command("TOGGLE"):
            sys.exit(0)
        script_path = os.path.abspath(__file__)
        subprocess.Popen(
            [sys.executable, script_path, "--daemon", "--auto-record"],
            start_new_session=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL
        )
        sys.exit(0)

    if "--show" in sys.argv:
        if send_socket_command("SHOW"):
            sys.exit(0)

    start_minimized = "--daemon" in sys.argv or "--minimized" in sys.argv
    auto_record = "--auto-record" in sys.argv

    if start_minimized:
        if send_socket_command("PING"):
            sys.exit(0)

    if not start_minimized and send_socket_command("SHOW"):
        sys.exit(0)

    logger, log_path = setup_logger("whisper-voice-typing", LOG_DIR, LOG_FILE_NAME)
    install_exception_hooks(logger)
    log_startup(logger, "Whisper Voice Typing Daemon", log_path=log_path)
    if not virtual_keyboard.available:
        logger.warning("Virtual keyboard (/dev/uinput) unavailable at startup; auto-paste will retry on demand.")

    if not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"):
        logger.error("No graphical display available (DISPLAY/WAYLAND_DISPLAY unset); exiting so systemd does not hang.")
        sys.exit(1)

    try:
        root = tk.Tk()
        app = VoiceTypingApp(root, start_minimized=start_minimized)
    except Exception:
        logger.exception("Failed to initialize Whisper Voice Typing UI")
        sys.exit(1)

    if auto_record:
        root.after(250, app.start_recording)

    logger.info("Whisper Voice Typing Daemon initialized successfully (start_minimized=%s)", start_minimized)
    root.mainloop()


if __name__ == "__main__":
    main()
