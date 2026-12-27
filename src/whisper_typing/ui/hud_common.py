"""Shared easing math, Cairo helpers, font factory, and JSON-line stdio utilities."""

import json
import math
import sys
import threading
from typing import Callable

from gi.repository import GLib, Pango


def clamp(v: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return lo if v < lo else (hi if v > hi else v)


def ease_out_cubic(t: float) -> float:
    t = clamp(t)
    return 1.0 - (1.0 - t) ** 3


def ease_in_cubic(t: float) -> float:
    t = clamp(t)
    return t ** 3


def ease_out_back(t: float, overshoot: float = 1.35) -> float:
    t = clamp(t)
    c1 = overshoot
    c3 = c1 + 1.0
    return 1.0 + c3 * ((t - 1.0) ** 3) + c1 * ((t - 1.0) ** 2)


def lerp(a: float, b: float, t: float) -> float:
    return a + (b - a) * t


def lerp_rgb(
    c1: tuple[float, float, float],
    c2: tuple[float, float, float],
    t: float,
) -> tuple[float, float, float]:
    return (lerp(c1[0], c2[0], t), lerp(c1[1], c2[1], t), lerp(c1[2], c2[2], t))


def rounded_rect(cr, x: float, y: float, w: float, h: float, r: float) -> None:
    r = max(0.0, min(r, w / 2.0, h / 2.0))
    cr.new_sub_path()
    cr.arc(x + w - r, y + r, r, -math.pi / 2.0, 0.0)
    cr.arc(x + w - r, y + h - r, r, 0.0, math.pi / 2.0)
    cr.arc(x + r, y + h - r, r, math.pi / 2.0, math.pi)
    cr.arc(x + r, y + r, r, math.pi, 1.5 * math.pi)
    cr.close_path()


def emit_event(event_name: str, **extra) -> None:
    payload = {"event": event_name}
    payload.update(extra)
    try:
        sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
        sys.stdout.flush()
    except OSError:
        pass


def clean_snippet(text: str, max_chars: int = 44) -> str:
    s = " ".join((text or "").replace("\r", " ").replace("\n", " ").split())
    if len(s) > max_chars:
        s = s[: max_chars - 1].rstrip() + "…"
    return s


def make_font_desc(
    size_pt: float,
    weight=Pango.Weight.MEDIUM,
    family: str = "Adwaita Sans, Cantarell, Noto Sans, Sans",
):
    desc = Pango.FontDescription()
    desc.set_family(family)
    desc.set_weight(weight)
    desc.set_absolute_size(size_pt * Pango.SCALE)
    return desc


def start_json_stdin_reader(on_message: Callable[[dict], bool], on_eof: Callable[[], None]) -> threading.Thread:
    """Read newline-delimited JSON messages on stdin in a daemon thread."""

    def reader() -> None:
        try:
            for line in sys.stdin:
                line = line.strip()
                if not line:
                    continue
                try:
                    msg = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(msg, dict) and on_message(msg):
                    return
        except OSError:
            pass
        GLib.idle_add(lambda: (on_eof(), False)[1])

    thread = threading.Thread(target=reader, name="ui-stdin", daemon=True)
    thread.start()
    return thread
