#!/usr/bin/env python3
"""
Whisper Voice-to-Text Application for Linux (KDE Wayland / X11)
Powered by Groq's whisper-large-v3-turbo model.
"""

import os
import sys
import json
import time
import signal
import socket
import struct
import fcntl
import threading
import subprocess
import tkinter as tk
from tkinter import ttk, messagebox, filedialog
from datetime import datetime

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
    "popup_notepad_on_transcribe": False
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
    try:
        proc = subprocess.Popen(["wl-copy"], stdin=subprocess.PIPE)
        proc.communicate(input=text.encode("utf-8"))
        return True
    except Exception:
        try:
            proc = subprocess.Popen(["xclip", "-selection", "clipboard"], stdin=subprocess.PIPE)
            proc.communicate(input=text.encode("utf-8"))
            return True
        except Exception as e:
            print(f"Clipboard copy error: {e}")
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
            dev_struct = dev_struct.ljust(1024, b"\x00")
            os.write(self.fd, dev_struct)
            fcntl.ioctl(self.fd, UI_DEV_CREATE)
            self.available = True
            print("Virtual keyboard device initialized successfully.")
        except Exception as e:
            print(f"Virtual keyboard init error: {e}")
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
            print(f"Paste simulation error: {e}")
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

    def start(self):
        if self.is_recording:
            return False
        if os.path.exists(AUDIO_TMP_PATH):
            try:
                os.remove(AUDIO_TMP_PATH)
            except Exception:
                pass

        cmd = [
            "ffmpeg", "-y",
            "-f", "pulse",
            "-i", "default",
            "-ar", "16000",
            "-ac", "1",
            "-c:a", "pcm_s16le",
            AUDIO_TMP_PATH
        ]
        try:
            self.process = subprocess.Popen(
                cmd,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL
            )
            self.is_recording = True
            self.start_time = time.time()
            return True
        except Exception as e:
            print(f"Failed to start ffmpeg: {e}")
            return False

    def stop(self):
        if not self.is_recording or not self.process:
            return None, 0
        self.is_recording = False
        try:
            self.process.send_signal(signal.SIGINT)
            self.process.wait(timeout=4)
        except Exception:
            try:
                self.process.kill()
            except Exception:
                pass
        self.process = None
        duration = time.time() - self.start_time
        if os.path.exists(AUDIO_TMP_PATH) and os.path.getsize(AUDIO_TMP_PATH) > 1000:
            return AUDIO_TMP_PATH, duration
        return None, duration


def transcribe_audio_groq(audio_path, api_key, model="whisper-large-v3-turbo", language=""):
    import requests
    if not api_key:
        return False, "Error: Groq API Key is not configured. Please open settings and add your API key."
    if not os.path.exists(audio_path):
        return False, "Error: Audio recording file not found."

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

    try:
        with open(audio_path, "rb") as f:
            files = {"file": (os.path.basename(audio_path), f, "audio/wav")}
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
            return False, f"Groq API Error ({resp.status_code}): {msg}"
    except requests.exceptions.Timeout:
        return False, "Error: Groq API request timed out."
    except Exception as e:
        return False, f"Error calling Groq API: {str(e)}"


class FloatingHud:
    """Floating borderless pill overlay at the top of the screen (unfocusable)."""
    def __init__(self, root):
        self.window = tk.Toplevel(root)
        self.window.withdraw()
        self.window.overrideredirect(True)
        self.window.attributes("-topmost", True)
        
        # Mark window as notification type so it never steals focus from active app
        try:
            self.window.wm_attributes("-type", "notification")
        except Exception:
            pass

        self.frame = tk.Frame(self.window, bg="#181825", highlightthickness=2)
        self.frame.pack(fill="both", expand=True)

        self.icon_label = tk.Label(self.frame, text="🎙️", font=("Sans", 14), bg="#181825", fg="#cdd6f4")
        self.icon_label.pack(side="left", padx=(14, 6), pady=8)

        self.text_label = tk.Label(self.frame, text="", font=("Sans", 11, "bold"), bg="#181825", fg="#cdd6f4")
        self.text_label.pack(side="left", padx=(0, 14), pady=8)

        self.hide_timer = None
        self._center_window(360, 48)

    def _center_window(self, width, height):
        screen_w = self.window.winfo_screenwidth()
        x = (screen_w - width) // 2
        y = 35
        self.window.geometry(f"{width}x{height}+{x}+{y}")

    def show_recording(self, elapsed_sec=0):
        if self.hide_timer:
            self.window.after_cancel(self.hide_timer)
            self.hide_timer = None
        
        mins = int(elapsed_sec) // 60
        secs = int(elapsed_sec) % 60
        time_str = f"{mins:02d}:{secs:02d}"

        self.frame.config(highlightbackground="#f38ba8", bg="#1e1e2e")
        self.icon_label.config(text="🔴", fg="#f38ba8", bg="#1e1e2e")
        self.text_label.config(
            text=f"Recording... [{time_str}]  (Press Super+Space to finish)",
            fg="#f38ba8",
            bg="#1e1e2e"
        )
        self._center_window(450, 48)
        self.window.deiconify()

    def show_transcribing(self):
        if self.hide_timer:
            self.window.after_cancel(self.hide_timer)
            self.hide_timer = None

        self.frame.config(highlightbackground="#f9e2af", bg="#1e1e2e")
        self.icon_label.config(text="⚡", fg="#f9e2af", bg="#1e1e2e")
        self.text_label.config(
            text="Transcribing with Whisper Large Turbo...",
            fg="#f9e2af",
            bg="#1e1e2e"
        )
        self._center_window(430, 48)
        self.window.deiconify()

    def show_success(self, snippet, auto_pasted=False):
        if self.hide_timer:
            self.window.after_cancel(self.hide_timer)
            self.hide_timer = None

        preview = (snippet[:36] + "...") if len(snippet) > 36 else snippet
        if not preview:
            preview = "(No speech detected)"

        label_prefix = "Pasted: " if auto_pasted else "Copied: "
        self.frame.config(highlightbackground="#a6e3a1", bg="#181825")
        self.icon_label.config(text="✅", fg="#a6e3a1", bg="#181825")
        self.text_label.config(
            text=f"{label_prefix}\"{preview}\"",
            fg="#a6e3a1",
            bg="#181825"
        )
        self._center_window(460, 48)
        self.window.deiconify()

        self.hide_timer = self.window.after(3000, self.hide)

    def show_error(self, err_msg):
        if self.hide_timer:
            self.window.after_cancel(self.hide_timer)
            self.hide_timer = None

        preview = (err_msg[:45] + "...") if len(err_msg) > 45 else err_msg
        self.frame.config(highlightbackground="#eba0ac", bg="#181825")
        self.icon_label.config(text="⚠️", fg="#eba0ac", bg="#181825")
        self.text_label.config(
            text=preview,
            fg="#eba0ac",
            bg="#181825"
        )
        self._center_window(460, 48)
        self.window.deiconify()

        self.hide_timer = self.window.after(4500, self.hide)

    def hide(self):
        self.window.withdraw()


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
        self.hud = FloatingHud(self.root)

        self.timer_after_id = None

        self._build_ui()
        self._start_socket_server()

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

        shortcut_lbl = tk.Label(
            header,
            text="Global Hotkey: Super + Space",
            font=("Sans", 9, "bold"),
            bg="#45475a",
            fg="#cdd6f4",
            padx=10,
            pady=4
        )
        shortcut_lbl.pack(side="right")

        # Control Bar
        control_bar = tk.Frame(main_frame, bg="#181825", padx=12, pady=10)
        control_bar.pack(fill="x", pady=(0, 12))

        self.record_btn = tk.Button(
            control_bar,
            text="🔴 Start Recording (Super+Space)",
            font=("Sans", 10, "bold"),
            bg="#f38ba8",
            fg="#11111b",
            activebackground="#eba0ac",
            relief="flat",
            padx=14,
            pady=6,
            command=self.toggle_recording
        )
        self.record_btn.pack(side="left")

        key_configured = bool(self.config.get("groq_api_key", "").strip())
        initial_status = "Ready. Press Super+Space anywhere to dictate." if key_configured else "⚠️ Please enter your Groq API key in Settings."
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
                text="✅ Direct Auto-Paste is ACTIVE! (Pressing Super+Space to stop will directly paste into your open input)",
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
        save_config(self.config)

    def save_settings(self):
        self._auto_save_settings()
        if self.config.get("groq_api_key"):
            self.status_label.config(text="Ready. Press Super+Space anywhere to dictate.", fg="#a6adc8")
        messagebox.showinfo("Saved", "Settings saved successfully!")

    def test_api_key(self):
        key = self.api_key_var.get().strip()
        if not key:
            messagebox.showwarning("Missing Key", "Please enter a Groq API Key first.")
            return

        def _test():
            import requests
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
                        self.status_label.config(text="Ready. Press Super+Space anywhere to dictate.", fg="#a6e3a1")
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

        self.status_label.config(text="Ready. Press Super+Space anywhere to dictate.", fg="#a6adc8")

        if self.recorder.start():
            play_sound("start")
            self.record_btn.config(
                text="⏹️ Stop Recording (Super+Space)",
                bg="#fab387"
            )
            self.status_label.config(text="🔴 Recording... Speak into your microphone.", fg="#f38ba8")
            self._update_timer()
            self.hud.show_recording(0)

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
            text="🔴 Start Recording (Super+Space)",
            bg="#f38ba8"
        )
        self.status_label.config(text="⚡ Transcribing with Whisper Large Turbo...", fg="#f9e2af")
        self.hud.show_transcribing()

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

        success, text = transcribe_audio_groq(audio_file, api_key, model, lang)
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
                    conn.close()
            except Exception as e:
                print(f"Socket server error: {e}")

        threading.Thread(target=server_loop, daemon=True).start()

    def show_window(self):
        self.root.deiconify()
        self.root.lift()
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

    start_minimized = "--daemon" in sys.argv
    auto_record = "--auto-record" in sys.argv

    if not start_minimized and send_socket_command("SHOW"):
        sys.exit(0)

    root = tk.Tk()
    app = VoiceTypingApp(root, start_minimized=start_minimized)

    if auto_record:
        root.after(250, app.start_recording)

    root.mainloop()


if __name__ == "__main__":
    main()
