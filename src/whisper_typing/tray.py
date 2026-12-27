"""KDE Plasma / Freedesktop StatusNotifierItem system tray integration (main-loop safe)."""

import logging
import os
from pathlib import Path
from typing import Callable

import dbus
import dbus.mainloop.glib
import dbus.service
from gi.repository import GLib

LOG = logging.getLogger("whisper-voice-typing")


class _StatusNotifierObject(dbus.service.Object):
    def __init__(
        self,
        bus: dbus.SessionBus,
        icons_dir: Path,
        is_recording: Callable[[], bool],
        on_activate: Callable[[], None],
        on_secondary: Callable[[], None],
    ) -> None:
        self._icons_dir = icons_dir
        self._is_recording = is_recording
        self._on_activate = on_activate
        self._on_secondary = on_secondary
        super().__init__(bus, "/StatusNotifierItem")

    @dbus.service.method("org.kde.StatusNotifierItem", in_signature="ii", out_signature="")
    def Activate(self, _x: int, _y: int) -> None:
        GLib.idle_add(lambda: (self._on_activate(), False)[1])

    @dbus.service.method("org.kde.StatusNotifierItem", in_signature="ii", out_signature="")
    def SecondaryActivate(self, _x: int, _y: int) -> None:
        GLib.idle_add(lambda: (self._on_secondary(), False)[1])

    @dbus.service.method("org.kde.StatusNotifierItem", in_signature="ii", out_signature="")
    def ContextMenu(self, _x: int, _y: int) -> None:
        GLib.idle_add(lambda: (self._on_secondary(), False)[1])

    @dbus.service.signal("org.kde.StatusNotifierItem")
    def NewIcon(self) -> None:
        pass

    @dbus.service.signal("org.kde.StatusNotifierItem")
    def NewToolTip(self) -> None:
        pass

    @dbus.service.signal("org.kde.StatusNotifierItem", signature="s")
    def NewStatus(self, _status: str) -> None:
        pass

    @dbus.service.method("org.freedesktop.DBus.Properties", in_signature="ss", out_signature="v")
    def Get(self, iface: str, prop: str):
        return self.GetAll(iface).get(prop, "")

    @dbus.service.method("org.freedesktop.DBus.Properties", in_signature="s", out_signature="a{sv}")
    def GetAll(self, _iface: str):
        is_rec = self._is_recording()
        icon = "whisper-voice-typing-recording" if is_rec else "whisper-voice-typing"
        status = "NeedsAttention" if is_rec else "Active"
        tip_text = (
            "Recording... (Tap Right Ctrl to stop)"
            if is_rec
            else "Click to dictate (Right Ctrl)\nRight-click to open Voice Typing"
        )
        return {
            "Category": "ApplicationStatus",
            "Id": "whisper-voice-typing",
            "Title": "Voice Typing (Whisper AI)",
            "Status": status,
            "IconName": icon,
            "OverlayIconName": "",
            "AttentionIconName": "whisper-voice-typing-recording",
            "AttentionMovieName": "",
            "IconThemePath": str(self._icons_dir) if self._icons_dir.is_dir() else "",
            "ItemIsMenu": False,
            "ToolTip": dbus.Struct(
                (icon, dbus.Array([], signature="(iiay)"), "Voice Typing (Right Ctrl)", tip_text),
                signature="sa(iiay)ss",
            ),
        }


class TrayIcon:
    """Registers SNI and retries safely on the GLib main loop (no cross-thread dbus calls)."""

    def __init__(
        self,
        icons_dir: Path,
        is_recording: Callable[[], bool],
        on_activate: Callable[[], None],
        on_secondary: Callable[[], None],
    ) -> None:
        self._icons_dir = icons_dir
        self._is_recording = is_recording
        self._on_activate = on_activate
        self._on_secondary = on_secondary
        self._bus = None
        self._bus_name = None
        self._sni: _StatusNotifierObject | None = None
        self._stopped = False

    def start(self) -> None:
        try:
            dbus.mainloop.glib.DBusGMainLoop(set_as_default=True)
            bus = dbus.SessionBus()
            service_name = f"org.kde.StatusNotifierItem-{os.getpid()}-1"
            self._bus_name = dbus.service.BusName(service_name, bus)
            self._bus = bus
            self._sni = _StatusNotifierObject(
                bus,
                self._icons_dir,
                self._is_recording,
                self._on_activate,
                self._on_secondary,
            )
        except Exception as exc:
            LOG.error("[Tray] D-Bus setup error: %s", exc)
            return

        attempts = {"n": 0}
        max_attempts = 6

        def _try_register() -> bool:
            if self._stopped or self._bus is None:
                return False
            attempts["n"] += 1
            n = attempts["n"]
            try:
                watcher = self._bus.get_object("org.kde.StatusNotifierWatcher", "/StatusNotifierWatcher")
                iface = dbus.Interface(watcher, "org.kde.StatusNotifierWatcher")
                iface.RegisterStatusNotifierItem(service_name)
                LOG.info("[Tray] Registered %s with StatusNotifierWatcher", service_name)
            except Exception as exc:
                if n < max_attempts:
                    delay = min(2 * n, 10)
                    LOG.warning("[Tray] Registration attempt %d/%d failed (%s); retrying in %ds", n, max_attempts, exc, delay)
                    GLib.timeout_add_seconds(delay, _try_register)
                else:
                    LOG.error("[Tray] Registration failed after %d attempts: %s", max_attempts, exc)
            return False

        _try_register()

    def refresh(self) -> None:
        if self._sni is None:
            return
        try:
            self._sni.NewIcon()
            self._sni.NewToolTip()
            self._sni.NewStatus("NeedsAttention" if self._is_recording() else "Active")
        except Exception as exc:
            LOG.debug("[Tray] Refresh failed: %s", exc)

    def stop(self) -> None:
        self._stopped = True
