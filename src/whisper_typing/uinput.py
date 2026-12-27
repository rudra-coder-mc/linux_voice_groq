"""Lazy Linux /dev/uinput virtual keyboard for zero-latency Ctrl+V auto-paste."""

import fcntl
import logging
import os
import struct
import threading
import time

LOG = logging.getLogger("whisper-voice-typing")

EV_SYN = 0x00
EV_KEY = 0x01
SYN_REPORT = 0
KEY_LEFTCTRL = 29
KEY_V = 47

UI_SET_EVBIT = 0x40045564
UI_SET_KEYBIT = 0x40045565
UI_DEV_CREATE = 0x5501
UI_DEV_DESTROY = 0x5502


def can_uinput() -> bool:
    try:
        with open("/dev/uinput", "wb"):
            return True
    except OSError:
        return False


class VirtualKeyboard:
    """Manages a persistent /dev/uinput keyboard device without import-time side effects."""

    def __init__(self) -> None:
        self._fd: int | None = None
        self._lock = threading.Lock()
        self.available = False

    def init_device(self) -> bool:
        with self._lock:
            return self._init_device_locked()

    def _init_device_locked(self) -> bool:
        if self._fd is not None and self.available:
            return True
        if not can_uinput():
            self.available = False
            return False

        fd: int | None = None
        try:
            fd = os.open("/dev/uinput", os.O_WRONLY | os.O_NONBLOCK)
            fcntl.ioctl(fd, UI_SET_EVBIT, EV_KEY)
            fcntl.ioctl(fd, UI_SET_KEYBIT, KEY_LEFTCTRL)
            fcntl.ioctl(fd, UI_SET_KEYBIT, KEY_V)

            name = b"WhisperVirtualKeyboard\x00".ljust(80, b"\x00")
            # struct uinput_user_dev: 80 (name) + 8 (input_id) + 4 (ff_effects_max) + 4*64*4 (abs arrays) = 1116 bytes
            dev_struct = struct.pack("80sHHHHi", name, 0x03, 0x01, 0x01, 1, 0).ljust(1116, b"\x00")
            os.write(fd, dev_struct)
            fcntl.ioctl(fd, UI_DEV_CREATE)

            self._fd = fd
            self.available = True
            LOG.info("Virtual keyboard device initialized (/dev/uinput)")
            return True
        except OSError as exc:
            LOG.warning("Virtual keyboard init error: %s", exc)
            if fd is not None:
                try:
                    os.close(fd)
                except OSError:
                    pass
            self._fd = None
            self.available = False
            return False

    def paste(self) -> bool:
        """Emit Ctrl+V via /dev/uinput. Safe to call from a background worker thread."""
        with self._lock:
            if not self.available or self._fd is None:
                if not self._init_device_locked():
                    return False
            assert self._fd is not None
            try:
                def emit(code: int, val: int) -> None:
                    ev = struct.pack("qqHHi", 0, 0, EV_KEY, code, val)
                    syn = struct.pack("qqHHi", 0, 0, EV_SYN, SYN_REPORT, 0)
                    os.write(self._fd, ev)
                    os.write(self._fd, syn)

                # Allow Wayland compositor clipboard update to settle.
                time.sleep(0.08)
                emit(KEY_LEFTCTRL, 1)
                time.sleep(0.03)
                emit(KEY_V, 1)
                time.sleep(0.04)
                emit(KEY_V, 0)
                time.sleep(0.03)
                emit(KEY_LEFTCTRL, 0)
                return True
            except OSError as exc:
                LOG.error("Paste simulation error: %s", exc)
                self._close_locked()
                return False

    def _close_locked(self) -> None:
        fd = self._fd
        self._fd = None
        self.available = False
        if fd is not None:
            try:
                fcntl.ioctl(fd, UI_DEV_DESTROY)
            except OSError:
                pass
            try:
                os.close(fd)
            except OSError:
                pass

    def close(self) -> None:
        with self._lock:
            self._close_locked()
