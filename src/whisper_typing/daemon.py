"""Headless GLib daemon coordinating recording, Groq APIs, HUD, dashboard, tray, and IPC."""

import logging
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
from datetime import datetime
from typing import Any

from gi.repository import GLib

from whisper_typing.clipboard import copy_to_clipboard, play_sound, send_desktop_notification
from whisper_typing.config import (
    ALLOWED_CONFIG_KEYS,
    DEFAULT_NOTES_PATH,
    ENABLE_AUTOPASTE_SCRIPT,
    ICONS_DIR,
    LOG_DIR,
    LOG_FILE_NAME,
    get_audio_tmp_path,
    get_socket_path,
    load_config,
    save_config,
    validate_config,
)
from whisper_typing.evdev_listener import RightCtrlListener
from whisper_typing.groq_client import GroqClient
from whisper_typing.ipc import UnixSocketServer
from whisper_typing.logging_setup import install_exception_hooks, log_startup, setup_logger
from whisper_typing.notes import format_notes_newest_first, parse_recent_history
from whisper_typing.recorder import AudioRecorder
from whisper_typing.subprocess_bridge import SubprocessBridge
from whisper_typing.tray import TrayIcon
from whisper_typing.uinput import VirtualKeyboard, can_uinput

LOG = logging.getLogger("whisper-voice-typing")


def _clean_appimage_ld_path() -> None:
    """Strip AppImage mount entries from LD_LIBRARY_PATH to prevent symbol lookup errors."""
    if "LD_LIBRARY_PATH" in os.environ:
        cleaned = [p for p in os.environ["LD_LIBRARY_PATH"].split(":") if "/tmp/.mount_" not in p and p]
        if cleaned:
            os.environ["LD_LIBRARY_PATH"] = ":".join(cleaned)
        else:
            os.environ.pop("LD_LIBRARY_PATH", None)


def _idle(fn, *args, **kwargs) -> None:
    def _cb() -> bool:
        fn(*args, **kwargs)
        return False

    GLib.idle_add(_cb)


class VoiceTypingDaemon:
    """Headless orchestrator connecting recorder, Groq client, auto-paste, overlays, and IPC."""

    def __init__(self, start_minimized: bool = False) -> None:
        self._config_lock = threading.Lock()
        self.config = load_config()
        self.audio_path = get_audio_tmp_path()
        self.recorder = AudioRecorder(self.audio_path, on_level=self._on_mic_level)
        self.groq = GroqClient()
        self.virtual_keyboard = VirtualKeyboard()
        self.virtual_keyboard.init_device()
        if not self.virtual_keyboard.available:
            LOG.warning("Virtual keyboard (/dev/uinput) unavailable at startup; auto-paste will retry on demand.")

        self._shutting_down = False
        self._pending_dashboard_page: str | None = None
        self.timer_source_id: int | None = None
        self.ui_state = "ready"
        self.ui_label = "Ready"
        self.history: list[dict[str, Any]] = []
        self.notes_text = ""

        self.hud = SubprocessBridge(
            tag="Whisper HUD",
            module_name="whisper_typing.ui.hud",
            on_event=lambda msg: _idle(self._on_hud_event, msg),
            lazy=False,
        )
        self.dashboard = SubprocessBridge(
            tag="Whisper UI",
            module_name="whisper_typing.ui.dashboard",
            on_event=lambda msg: _idle(self._on_dashboard_event, msg),
            lazy=True,
        )
        self.tray = TrayIcon(
            icons_dir=ICONS_DIR,
            is_recording=lambda: self.recorder.is_recording,
            on_activate=self.toggle_recording,
            on_secondary=lambda: self.show_window("notepad"),
        )
        self.evdev = RightCtrlListener(on_toggle=lambda: _idle(self.toggle_recording))
        self.ipc = UnixSocketServer(get_socket_path(), self._handle_ipc_command)

        self._load_notes_file()
        self.ipc.start()
        self.evdev.start()
        self.tray.start()

        if not start_minimized:
            self.show_window("notepad")

    def shutdown(self) -> None:
        if self._shutting_down:
            return
        self._shutting_down = True
        if self.timer_source_id is not None:
            GLib.source_remove(self.timer_source_id)
            self.timer_source_id = None
        self.evdev.stop()
        self.ipc.stop()
        self.tray.stop()
        if self.recorder.is_recording:
            self.recorder.stop()
        self.dashboard.shutdown()
        self.hud.shutdown()
        self.virtual_keyboard.close()
        self.groq.close()

    def _get_config_copy(self) -> dict[str, Any]:
        with self._config_lock:
            return self.config.copy()

    def _load_notes_file(self) -> None:
        notes_path = self._get_config_copy().get("notepad_file_path", str(DEFAULT_NOTES_PATH))
        if os.path.exists(notes_path):
            try:
                with open(notes_path, "r", encoding="utf-8") as fh:
                    self.notes_text = fh.read()
                    self.history = parse_recent_history(self.notes_text)
            except OSError as exc:
                LOG.warning("Failed to read notes file %s: %s", notes_path, exc)

    def _set_ui_state(self, state: str, label: str = "") -> None:
        self.ui_state = state
        self.ui_label = label or state.capitalize()
        self.dashboard.send({"cmd": "state", "state": state, "label": self.ui_label})

    def _on_mic_level(self, level: float) -> None:
        if not self._shutting_down:
            self.hud.send({"cmd": "level", "value": round(float(level), 3)})

    def _on_hud_event(self, msg: dict[str, Any]) -> None:
        if msg.get("event") == "click":
            self.toggle_recording()

    def _on_dashboard_event(self, msg: dict[str, Any]) -> None:
        ev = msg.get("event")
        if ev == "ready":
            self._load_notes_file()
            self.dashboard.send({
                "cmd": "init",
                "config": self._get_config_copy(),
                "notes_text": format_notes_newest_first(self.notes_text),
                "history": self.history,
                "uinput_ok": can_uinput(),
                "state": self.ui_state,
                "status_text": self.ui_label,
            })
            if self._pending_dashboard_page is not None:
                page = self._pending_dashboard_page
                self._pending_dashboard_page = None
                self.dashboard.send({"cmd": "show", "page": page})
        elif ev == "toggle_recording":
            self.toggle_recording()
        elif ev == "update_config":
            patch = msg.get("patch") or {}
            if isinstance(patch, dict):
                safe_patch = {k: v for k, v in patch.items() if k in ALLOWED_CONFIG_KEYS}
                if safe_patch:
                    with self._config_lock:
                        merged = self.config.copy()
                        merged.update(safe_patch)
                        self.config = validate_config(merged)
                        snapshot = self.config.copy()
                    save_config(snapshot)
        elif ev == "test_api_key":
            self.test_api_key(msg.get("key") or "")
        elif ev == "copy_text":
            copy_to_clipboard(msg.get("text") or "")
        elif ev == "open_editor":
            self.open_in_external_editor()
        elif ev == "save_file":
            self.save_text_file(msg.get("path") or "", msg.get("content") or "")
        elif ev == "clear_text":
            self.notes_text = ""
        elif ev == "enable_autopaste":
            self.open_enable_autopaste_terminal()
        elif ev == "refresh_uinput":
            self.dashboard.send({"cmd": "uinput_status", "ok": can_uinput()})

    def show_window(self, page: str = "notepad") -> None:
        self._pending_dashboard_page = page or "notepad"
        if not self.dashboard.is_running():
            self.dashboard.ensure_started()
        elif self.dashboard.is_ready():
            self.dashboard.send({"cmd": "show", "page": self._pending_dashboard_page})
            self._pending_dashboard_page = None

    def test_api_key(self, key: str) -> None:
        key = (key or "").strip()
        if not key:
            self.dashboard.send({"cmd": "api_test_result", "ok": False, "message": "Enter an API key first."})
            return

        def _test() -> None:
            ok, message = self.groq.verify_api_key(key)
            if ok:
                with self._config_lock:
                    self.config["groq_api_key"] = key
                    snapshot = self.config.copy()
                save_config(snapshot)
                _idle(self._set_ui_state, "ready", "Ready")
            _idle(self.dashboard.send, {"cmd": "api_test_result", "ok": ok, "message": message})

        threading.Thread(target=_test, name="groq-key-test", daemon=True).start()

    def open_enable_autopaste_terminal(self) -> None:
        cmd: list[str] | None = None
        for term in ("konsole", "ghostty", "kitty", "gnome-terminal", "xfce4-terminal", "xterm", "x-terminal-emulator"):
            path = shutil.which(term)
            if path:
                if term == "gnome-terminal":
                    cmd = [path, "--", "bash", str(ENABLE_AUTOPASTE_SCRIPT)]
                else:
                    cmd = [path, "-e", "bash", str(ENABLE_AUTOPASTE_SCRIPT)]
                break

        if not cmd:
            self.dashboard.send({"cmd": "toast", "message": "No supported terminal emulator found."})
            return

        try:
            subprocess.Popen(cmd)
            GLib.timeout_add(4500, self._recheck_uinput_cb)
        except OSError as exc:
            LOG.error("Failed to launch terminal for autopaste setup: %s", exc)
            self.dashboard.send({"cmd": "toast", "message": f"Failed to open terminal: {exc}"})

    def _recheck_uinput_cb(self) -> bool:
        self.dashboard.send({"cmd": "uinput_status", "ok": can_uinput()})
        return False

    def open_in_external_editor(self) -> None:
        notes_path = self._get_config_copy().get("notepad_file_path", str(DEFAULT_NOTES_PATH))
        if not os.path.exists(notes_path):
            try:
                with open(notes_path, "w", encoding="utf-8") as fh:
                    fh.write(self.notes_text)
            except OSError:
                pass
        try:
            subprocess.Popen(["xdg-open", notes_path], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError as exc:
            LOG.error("Failed to open editor: %s", exc)
            self.dashboard.send({"cmd": "toast", "message": f"Failed to open editor: {exc}"})

    def save_text_file(self, path: str, content: str) -> None:
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(content)
            self.dashboard.send({"cmd": "toast", "message": f"Saved to {os.path.basename(path)}"})
        except OSError as exc:
            LOG.error("Save error: %s", exc)
            self.dashboard.send({"cmd": "toast", "message": f"Save failed: {exc}"})

    def toggle_recording(self) -> None:
        if self.recorder.is_recording:
            self.stop_recording()
        else:
            self.start_recording()

    def start_recording(self) -> None:
        fresh = load_config()
        with self._config_lock:
            self.config = fresh
        key = fresh.get("groq_api_key", "").strip()
        if not key:
            self.show_window("settings")
            self._set_ui_state("error", "API key missing")
            self.hud.send({"cmd": "error", "text": "Please set your Groq API Key in Settings", "duration_ms": 4500})
            return

        if self.recorder.start(compress=fresh.get("compress_audio", True)):
            play_sound("start", enabled=fresh.get("sound_effects", True))
            self._set_ui_state("recording", "00:00")
            if self.timer_source_id is not None:
                GLib.source_remove(self.timer_source_id)
            self.timer_source_id = GLib.timeout_add(1000, self._update_timer)
            self.hud.send({"cmd": "recording", "elapsed": 0.0})
            self.tray.refresh()
        else:
            self._set_ui_state("error", "Microphone failed")
            self.hud.send({"cmd": "error", "text": "Microphone recording failed", "duration_ms": 4500})

    def _update_timer(self) -> bool:
        if not self.recorder.is_recording:
            self.timer_source_id = None
            return False
        elapsed = time.monotonic() - self.recorder.start_time
        self.hud.send({"cmd": "recording", "elapsed": float(elapsed)})
        mins = int(elapsed) // 60
        secs = int(elapsed) % 60
        self._set_ui_state("recording", f"{mins:02d}:{secs:02d}")
        return True

    def stop_recording(self) -> None:
        if self.timer_source_id is not None:
            GLib.source_remove(self.timer_source_id)
            self.timer_source_id = None

        cfg = self._get_config_copy()
        play_sound("stop", enabled=cfg.get("sound_effects", True))
        self._set_ui_state("transcribing", "Transcribing...")
        self.hud.send({"cmd": "transcribing"})
        self.tray.refresh()

        audio_file, _duration = self.recorder.stop()
        if not audio_file:
            self._set_ui_state("error", "Recording too short")
            self.hud.send({"cmd": "error", "text": "Recording too short", "duration_ms": 4500})
            return

        threading.Thread(
            target=self._process_transcription,
            args=(audio_file, cfg),
            name="whisper-transcribe",
            daemon=True,
        ).start()

    def _process_transcription(self, audio_file: str, cfg: dict[str, Any]) -> None:
        api_key = cfg.get("groq_api_key", "").strip()
        try:
            success, text = self.groq.transcribe_audio(
                audio_file,
                api_key,
                model=cfg.get("model", "whisper-large-v3-turbo"),
                language=cfg.get("language", ""),
                compress=cfg.get("compress_audio", True),
            )
        except Exception as exc:
            success, text = False, f"Error transcribing audio: {exc}"
        finally:
            if os.path.exists(audio_file):
                try:
                    os.remove(audio_file)
                except OSError:
                    pass

        polished = False
        polish_note = ""
        if success and cfg.get("ai_polish", True) and text and len(text.strip()) >= 3:
            _idle(self._on_polish_started)
            ok_polish, refined, err_msg, _ms = self.groq.refine_transcript(
                text,
                api_key,
                model=cfg.get("polish_model", "qwen/qwen3.8-27b"),
                style=cfg.get("polish_style", "clean"),
                custom_vocab=cfg.get("polish_custom_vocab", ""),
                extra_instructions=cfg.get("polish_extra_instructions", ""),
            )
            if ok_polish and refined:
                text = refined
                polished = True
            else:
                polish_note = err_msg or "cleanup skipped"

        # Copy & auto-paste off the GLib main loop so uinput sleeps never freeze UI/IPC.
        pasted = False
        if success and text.strip():
            clean_text = text.strip()
            if cfg.get("copy_to_clipboard", True):
                copy_to_clipboard(clean_text)
            if cfg.get("auto_paste", True):
                pasted = self.virtual_keyboard.paste()

        _idle(self._on_transcription_complete, success, text, polished, polish_note, pasted)

    def _on_polish_started(self) -> None:
        self._set_ui_state("polishing", "Polishing...")
        self.hud.send({"cmd": "polishing"})

    def _on_transcription_complete(
        self,
        success: bool,
        text: str,
        polished: bool = False,
        polish_note: str = "",
        pasted: bool = False,
    ) -> None:
        cfg = self._get_config_copy()
        sound_enabled = cfg.get("sound_effects", True)

        if not success:
            play_sound("error", enabled=sound_enabled)
            self._set_ui_state("error", text)
            self.hud.send({"cmd": "error", "text": text, "duration_ms": 4500})
            send_desktop_notification("Whisper Transcription Failed", text)
            return

        text = text.strip()
        if not text:
            self._set_ui_state("ready", "No speech detected")
            self.hud.send({"cmd": "success", "text": "", "auto_pasted": False, "duration_ms": 3000})
            return

        play_sound("success", enabled=sound_enabled)

        if pasted:
            label = "Polished & pasted" if polished else ("Pasted raw" if polish_note else "Pasted")
        else:
            label = "Polished & copied" if polished else ("Copied raw" if polish_note else "Copied")
        self._set_ui_state("success", label)
        self.hud.send({"cmd": "success", "text": text, "auto_pasted": bool(pasted), "duration_ms": 3000})

        now = datetime.now()
        timestamp = now.strftime("%Y-%m-%d %H:%M:%S")
        short_time = now.strftime("%H:%M:%S")
        note_entry = f"[{timestamp}]\n{text}\n\n"
        self.notes_text += note_entry
        self.history.insert(0, {"time": short_time, "text": text, "polished": polished})
        self.history = self.history[:15]

        self.dashboard.send({"cmd": "prepend_note", "note": note_entry})
        self.dashboard.send({"cmd": "history", "items": self.history})

        if cfg.get("save_to_notepad_file", True):
            notes_path = cfg.get("notepad_file_path", str(DEFAULT_NOTES_PATH))
            try:
                with open(notes_path, "a", encoding="utf-8") as fh:
                    fh.write(note_entry)
            except OSError as exc:
                LOG.warning("Error appending to notes file: %s", exc)

        if cfg.get("popup_notepad_on_transcribe", False):
            self.show_window("notepad")

        summary = text if len(text) <= 120 else (text[:117] + "...")
        notif_title = "Voice Dictation (Pasted)" if pasted else "Voice Dictation (Copied)"
        send_desktop_notification(notif_title, summary)

    def _handle_ipc_command(self, data: str) -> str:
        if data == "PING":
            return "PONG"
        if data == "TOGGLE":
            _idle(self.toggle_recording)
            return "OK"
        if data == "SHOW":
            _idle(self.show_window, "notepad")
            return "OK"
        if data == "SETTINGS":
            _idle(self.show_window, "settings")
            return "OK"
        if data == "STATUS":
            return "RECORDING" if self.recorder.is_recording else self.ui_state.upper()
        return "ERR unknown command"


def run_daemon(start_minimized: bool = False, auto_record: bool = False) -> None:
    _clean_appimage_ld_path()
    logger, log_path = setup_logger("whisper-voice-typing", str(LOG_DIR), LOG_FILE_NAME)
    install_exception_hooks(logger)
    log_startup(logger, "Whisper Voice Typing Daemon", log_path=log_path)

    if not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"):
        logger.error("No graphical display available (DISPLAY/WAYLAND_DISPLAY unset); exiting.")
        sys.exit(1)

    app = VoiceTypingDaemon(start_minimized=start_minimized)
    if auto_record:
        GLib.timeout_add(250, lambda: (app.start_recording(), False)[1])

    logger.info("Whisper Voice Typing Daemon initialized (start_minimized=%s)", start_minimized)
    loop = GLib.MainLoop()

    def _shutdown_now(*_args) -> bool:
        app.shutdown()
        if loop.is_running():
            loop.quit()
        return False

    GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGTERM, _shutdown_now)
    GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGINT, _shutdown_now)
    try:
        loop.run()
    finally:
        app.shutdown()
