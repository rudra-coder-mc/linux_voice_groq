"""Clipboard copy & sound/notification helpers for Wayland and X11."""

import logging
import os
import subprocess

LOG = logging.getLogger("whisper-voice-typing")

SOUND_FILES = {
    "start": "/usr/share/sounds/freedesktop/stereo/audio-volume-change.oga",
    "stop": "/usr/share/sounds/freedesktop/stereo/bell.oga",
    "success": "/usr/share/sounds/freedesktop/stereo/complete.oga",
    "error": "/usr/share/sounds/freedesktop/stereo/dialog-warning.oga",
}


def copy_to_clipboard(text: str, timeout: float = 3.0) -> bool:
    """
    Copy text to Wayland (wl-copy) or X11 (xclip).

    Note: wl-copy forks a background process to keep serving the Wayland selection.
    Inheriting stderr=PIPE causes subprocess.run() to hang waiting for EOF until the
    selection is overwritten; redirecting stdout/stderr to DEVNULL returns immediately.
    """
    errors: list[str] = []
    payload = text.encode("utf-8")

    for cmd in (["wl-copy"], ["xclip", "-selection", "clipboard"]):
        try:
            proc = subprocess.run(
                cmd,
                input=payload,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=timeout,
            )
            if proc.returncode == 0:
                return True
            errors.append(f"{cmd[0]} rc={proc.returncode}")
        except FileNotFoundError:
            errors.append(f"{cmd[0]} not found")
        except subprocess.SubprocessError as exc:
            errors.append(f"{cmd[0]} error: {exc}")

    LOG.error("Clipboard copy failed: %s", "; ".join(errors))
    return False


def play_sound(sound_name: str, enabled: bool = True) -> None:
    if not enabled:
        return
    path = SOUND_FILES.get(sound_name)
    if path and os.path.exists(path):
        try:
            subprocess.Popen(["paplay", path], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError as exc:
            LOG.debug("Sound playback failed (%s): %s", sound_name, exc)


def send_desktop_notification(title: str, body: str) -> None:
    try:
        subprocess.Popen(
            ["notify-send", "-a", "Whisper Voice", "-i", "audio-input-microphone", "-t", "4000", title, body],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except OSError as exc:
        LOG.debug("Desktop notification failed: %s", exc)
