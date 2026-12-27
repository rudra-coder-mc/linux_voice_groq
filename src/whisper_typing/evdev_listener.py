"""Filtered kernel evdev listener using select.poll() for single-tap Right Ctrl toggle."""

import glob
import logging
import os
import select
import struct
import threading
import time
from typing import Callable

LOG = logging.getLogger("whisper-voice-typing")

EVENT_FORMAT = "llHHi"
EVENT_SIZE = struct.calcsize(EVENT_FORMAT)
EV_KEY = 1
KEY_RIGHTCTRL = 97
TOGGLE_KEYS = {KEY_RIGHTCTRL}


def _discover_keyboard_devices() -> set[str]:
    paths: set[str] = set()
    for pattern in ("/dev/input/by-id/*kbd*", "/dev/input/by-path/*kbd*"):
        for path in glob.glob(pattern):
            try:
                paths.add(os.path.realpath(path))
            except OSError:
                continue
    return paths


class RightCtrlListener:
    """Invokes callback on single tap of Right Ctrl without interfering with Ctrl chords."""

    def __init__(self, on_toggle: Callable[[], None], max_tap_s: float = 0.45, debounce_s: float = 0.3) -> None:
        self.on_toggle = on_toggle
        self.max_tap_s = max_tap_s
        self.debounce_s = debounce_s
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="whisper-evdev", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()

    def _run(self) -> None:
        last_toggle_time = 0.0
        active_key: tuple[int, int] | None = None
        key_down_time = 0.0
        other_pressed = False
        last_no_dev_log = 0.0
        last_no_fd_log = 0.0

        while not self._stop_event.is_set():
            dev_paths = _discover_keyboard_devices()
            if not dev_paths:
                now = time.monotonic()
                if now - last_no_dev_log > 60.0:
                    LOG.warning("[evdev] No keyboard devices found under /dev/input/by-{id,path}")
                    last_no_dev_log = now
                self._stop_event.wait(2.0)
                continue

            poller = select.poll()
            fds: dict[int, str] = {}
            open_errors: list[str] = []
            for path in dev_paths:
                try:
                    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
                    poller.register(fd, select.POLLIN | select.POLLERR | select.POLLHUP)
                    fds[fd] = path
                except OSError as exc:
                    open_errors.append(f"{path}: {exc}")

            if not fds:
                now = time.monotonic()
                if now - last_no_fd_log > 60.0:
                    LOG.warning("[evdev] Unable to open any keyboard device: %s", "; ".join(open_errors))
                    last_no_fd_log = now
                self._stop_event.wait(2.0)
                continue

            try:
                while not self._stop_event.is_set():
                    events = poller.poll(1000)
                    need_rescan = False
                    for fd, revents in events:
                        if revents & (select.POLLERR | select.POLLHUP):
                            need_rescan = True
                            break
                        if not (revents & select.POLLIN):
                            continue
                        try:
                            data = os.read(fd, EVENT_SIZE * 16)
                        except OSError:
                            need_rescan = True
                            break
                        offset = 0
                        while offset + EVENT_SIZE <= len(data):
                            _sec, _usec, ev_type, code, val = struct.unpack_from(EVENT_FORMAT, data, offset)
                            offset += EVENT_SIZE
                            if ev_type != EV_KEY:
                                continue
                            if code in TOGGLE_KEYS:
                                if val == 1:
                                    active_key = (fd, code)
                                    key_down_time = time.monotonic()
                                    other_pressed = False
                                elif val == 0 and active_key == (fd, code):
                                    active_key = None
                                    now = time.monotonic()
                                    if (
                                        not other_pressed
                                        and (now - key_down_time < self.max_tap_s)
                                        and (now - last_toggle_time > self.debounce_s)
                                    ):
                                        last_toggle_time = now
                                        self.on_toggle()
                            elif active_key is not None and val == 1:
                                other_pressed = True
                    if need_rescan:
                        break
            except OSError as exc:
                LOG.debug("[evdev] Poll loop interrupted: %s", exc)
            finally:
                for fd in list(fds):
                    try:
                        poller.unregister(fd)
                    except (OSError, KeyError):
                        pass
                    try:
                        os.close(fd)
                    except OSError:
                        pass
                active_key = None
                if not self._stop_event.is_set():
                    self._stop_event.wait(1.0)
