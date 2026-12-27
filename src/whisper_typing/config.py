"""XDG paths, secure permissions (0o600/0o700), schema validation, and atomic config persistence."""

import json
import logging
import os
import tempfile
from pathlib import Path
from typing import Any

LOG = logging.getLogger("whisper-voice-typing")

PACKAGE_DIR = Path(__file__).resolve().parent
REPO_ROOT = PACKAGE_DIR.parent.parent
ICONS_DIR = PACKAGE_DIR / "assets" / "icons"
ENABLE_AUTOPASTE_SCRIPT = REPO_ROOT / "enable_autopaste.sh"

CONFIG_DIR = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "groq-whisper"
CONFIG_FILE = CONFIG_DIR / "config.json"
LOG_DIR = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share") / "groq-whisper" / "logs"
LOG_FILE_NAME = "whisper.log"
DEFAULT_NOTES_PATH = Path.home() / "Desktop" / "Voice_Notes.txt"

POSSIBLE_KEY_PATHS = [
    Path.home() / "Documents" / "groq api_key",
    Path.home() / "groq_api_key",
    Path.home() / ".groq_key",
    Path.home() / "Documents" / "groq_key.txt",
]

ALLOWED_CONFIG_KEYS = {
    "groq_api_key",
    "model",
    "language",
    "auto_paste",
    "copy_to_clipboard",
    "save_to_notepad_file",
    "notepad_file_path",
    "sound_effects",
    "popup_notepad_on_transcribe",
    "compress_audio",
    "ai_polish",
    "polish_model",
    "polish_style",
    "polish_custom_vocab",
    "polish_extra_instructions",
}

DEFAULT_CONFIG: dict[str, Any] = {
    "groq_api_key": "",
    "model": "whisper-large-v3-turbo",
    "language": "",
    "auto_paste": True,
    "copy_to_clipboard": True,
    "save_to_notepad_file": True,
    "notepad_file_path": str(DEFAULT_NOTES_PATH),
    "sound_effects": True,
    "popup_notepad_on_transcribe": False,
    "compress_audio": True,
    "ai_polish": True,
    "polish_model": "qwen/qwen3.8-27b",
    "polish_style": "clean",
    "polish_custom_vocab": "Groq, Whisper, Qwen, GPT-OSS, FFmpeg, Wispr Flow, Wayland, KRunner",
    "polish_extra_instructions": "",
}


def get_runtime_dir() -> Path:
    """Return a private (0o700) per-user runtime directory for sockets and temp audio."""
    xdg_runtime = os.environ.get("XDG_RUNTIME_DIR")
    if xdg_runtime:
        base = Path(xdg_runtime) / "whisper-voice-typing"
    else:
        base = Path(tempfile.gettempdir()) / f"whisper-voice-typing-{os.getuid()}"
    base.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(base, 0o700)
    except OSError as exc:
        LOG.warning("Could not enforce 0700 on runtime dir %s: %s", base, exc)
    return base


def get_socket_path() -> Path:
    return get_runtime_dir() / "daemon.sock"


def get_audio_tmp_path() -> Path:
    return get_runtime_dir() / "recording.wav"


def find_stored_api_key() -> str:
    env_key = os.environ.get("GROQ_API_KEY")
    if env_key and env_key.strip():
        return env_key.strip()

    for path in POSSIBLE_KEY_PATHS:
        if path.exists():
            try:
                content = path.read_text(encoding="utf-8").strip()
                if content.startswith("gsk_") or len(content) > 20:
                    return content
            except OSError:
                continue
    return ""


def validate_config(raw: dict[str, Any]) -> dict[str, Any]:
    """Merge untrusted config dict over defaults and drop unknown keys."""
    cfg = DEFAULT_CONFIG.copy()
    for key in ALLOWED_CONFIG_KEYS:
        if key in raw:
            cfg[key] = raw[key]

    cfg["groq_api_key"] = str(cfg.get("groq_api_key") or "").strip()
    cfg["model"] = str(cfg.get("model") or "whisper-large-v3-turbo").strip()
    cfg["language"] = str(cfg.get("language") or "").strip().lower()
    cfg["notepad_file_path"] = str(cfg.get("notepad_file_path") or DEFAULT_NOTES_PATH)
    cfg["polish_model"] = str(cfg.get("polish_model") or "qwen/qwen3.8-27b").strip()
    style = str(cfg.get("polish_style") or "clean").strip()
    cfg["polish_style"] = style if style in ("clean", "format", "rewrite") else "clean"
    cfg["polish_custom_vocab"] = str(cfg.get("polish_custom_vocab") or "")
    cfg["polish_extra_instructions"] = str(cfg.get("polish_extra_instructions") or "")
    for flag in (
        "auto_paste",
        "copy_to_clipboard",
        "save_to_notepad_file",
        "sound_effects",
        "popup_notepad_on_transcribe",
        "compress_audio",
        "ai_polish",
    ):
        cfg[flag] = bool(cfg.get(flag))
    return cfg


def save_config(cfg: dict[str, Any], config_file: Path = CONFIG_FILE) -> bool:
    """Atomically save config JSON with mode 0o600 (protects API key)."""
    validated = validate_config(cfg)
    try:
        config_file.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(config_file.parent, 0o700)
        except OSError:
            pass
        fd, tmp_name = tempfile.mkstemp(prefix=f".{config_file.name}.", suffix=".tmp", dir=str(config_file.parent))
        try:
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(validated, fh, indent=2, ensure_ascii=False)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp_name, config_file)
        except Exception:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise
        return True
    except OSError as exc:
        LOG.error("Error saving config %s: %s", config_file, exc)
        return False


def load_config(config_file: Path = CONFIG_FILE) -> dict[str, Any]:
    cfg = DEFAULT_CONFIG.copy()
    if config_file.exists():
        try:
            with open(config_file, "r", encoding="utf-8") as fh:
                saved = json.load(fh)
            if isinstance(saved, dict):
                cfg = validate_config(saved)
            # Tighten legacy world-readable permissions automatically.
            try:
                if (os.stat(config_file).st_mode & 0o077) != 0:
                    os.chmod(config_file, 0o600)
            except OSError:
                pass
        except (OSError, json.JSONDecodeError) as exc:
            LOG.warning("Error loading config %s; using defaults: %s", config_file, exc)

    if not cfg.get("groq_api_key"):
        found_key = find_stored_api_key()
        if found_key:
            cfg["groq_api_key"] = found_key
    return cfg
