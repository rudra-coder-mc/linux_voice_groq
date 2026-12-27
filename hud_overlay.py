#!/usr/bin/env python3
"""
macOS Dynamic Island–style floating pill HUD for Whisper Voice Typing.
Uses GTK 4 + gtk4-layer-shell (Wayland Overlay Layer) + Cairo/PangoCairo.
Reads JSON commands on stdin and emits JSON events on stdout.
Live audio waveform reads PCM amplitude read-only from the recording WAV tail.
Never steals keyboard focus (KeyboardMode.NONE).
"""

import ctypes
import json
import math
import os
import struct
import sys
import threading
import time
import traceback

# Must be loaded BEFORE libwayland-client / GTK initialization.
try:
    ctypes.CDLL("libgtk4-layer-shell.so.0", mode=ctypes.RTLD_GLOBAL)
except OSError:
    pass

import cairo
import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Pango", "1.0")
gi.require_version("PangoCairo", "1.0")
try:
    gi.require_version("Gtk4LayerShell", "1.0")
    from gi.repository import Gtk4LayerShell
    HAS_LAYER_SHELL = True
except (ValueError, ImportError):
    HAS_LAYER_SHELL = False

from gi.repository import Gdk, GLib, Gtk, Pango, PangoCairo


AUDIO_TMP_PATH = "/tmp/groq_whisper_record.wav"
CANVAS_W = 580
CANVAS_H = 112
PILL_H = 48
BASE_TOP_Y = 20
MIN_PILL_W = 240
MAX_PILL_W = 510


def _clamp(v, lo=0.0, hi=1.0):
    return lo if v < lo else (hi if v > hi else v)


def _ease_out_cubic(t):
    t = _clamp(t)
    return 1.0 - (1.0 - t) ** 3


def _ease_in_cubic(t):
    t = _clamp(t)
    return t ** 3


def _ease_out_back(t, overshoot=1.35):
    t = _clamp(t)
    c1 = overshoot
    c3 = c1 + 1.0
    return 1.0 + c3 * ((t - 1.0) ** 3) + c1 * ((t - 1.0) ** 2)


def _lerp(a, b, t):
    return a + (b - a) * t


def _lerp_rgb(c1, c2, t):
    return (
        _lerp(c1[0], c2[0], t),
        _lerp(c1[1], c2[1], t),
        _lerp(c1[2], c2[2], t),
    )


def _rounded_rect(cr, x, y, w, h, r):
    r = max(0.0, min(r, w / 2.0, h / 2.0))
    cr.new_sub_path()
    cr.arc(x + w - r, y + r, r, -math.pi / 2.0, 0.0)
    cr.arc(x + w - r, y + h - r, r, 0.0, math.pi / 2.0)
    cr.arc(x + r, y + h - r, r, math.pi / 2.0, math.pi)
    cr.arc(x + r, y + r, r, math.pi, 1.5 * math.pi)
    cr.close_path()


def _emit_event(event_name, **extra):
    payload = {"event": event_name}
    payload.update(extra)
    try:
        sys.stdout.write(json.dumps(payload) + "\n")
        sys.stdout.flush()
    except Exception:
        pass


def _clean_snippet(text, max_chars=44):
    s = " ".join((text or "").replace("\r", " ").replace("\n", " ").split())
    if len(s) > max_chars:
        s = s[: max_chars - 1].rstrip() + "…"
    return s


def _make_font_desc(size_pt, weight=Pango.Weight.MEDIUM, family="Adwaita Sans, Cantarell, Noto Sans, Sans"):
    desc = Pango.FontDescription()
    desc.set_family(family)
    desc.set_weight(weight)
    desc.set_absolute_size(size_pt * Pango.SCALE)
    return desc


def _sample_wav_level(path=AUDIO_TMP_PATH):
    """Read-only tail peek of the live 16-bit PCM WAV file for real mic level."""
    try:
        if not os.path.exists(path):
            return 0.0
        size = os.path.getsize(path)
        if size <= 100:
            return 0.0
        read_bytes = min(1280, size - 44)
        # Keep 2-byte sample alignment
        read_bytes = read_bytes - (read_bytes % 2)
        if read_bytes < 64:
            return 0.0
        with open(path, "rb") as f:
            f.seek(size - read_bytes)
            data = f.read(read_bytes)
        n = len(data) // 2
        if n < 16:
            return 0.0
        samples = struct.unpack_from(f"<{n}h", data, 0)
        sq = 0.0
        for s in samples:
            sq += s * s
        rms = math.sqrt(sq / n) / 32768.0
        # Soft perceptual curve so quiet speech animates crisply
        return _clamp((rms / 0.14) ** 0.62)
    except Exception:
        return 0.0


STATE_COLORS = {
    "recording": (1.0, 0.27, 0.23),      # Apple system ruby red
    "transcribing": (1.0, 0.80, 0.22),   # warm amber-gold
    "polishing": (0.72, 0.56, 1.0),      # soft violet/lavender
    "success": (0.19, 0.82, 0.35),       # Apple system emerald green
    "error": (1.0, 0.41, 0.38),          # soft coral red
}


class DynamicIslandWhisper:
    def __init__(self, app):
        self.app = app
        self.win = Gtk.ApplicationWindow(application=app)
        self.win.set_title("Whisper Voice HUD")
        self.win.set_decorated(False)
        self.win.set_resizable(False)
        self.win.set_focusable(False)
        self.win.set_default_size(CANVAS_W, CANVAS_H)

        css = Gtk.CssProvider()
        css.load_from_data(b"""
            window, window.background {
                background: transparent;
                background-color: transparent;
                box-shadow: none;
                border: none;
            }
        """)
        Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(),
            css,
            Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION,
        )

        if HAS_LAYER_SHELL and Gtk4LayerShell.is_supported():
            Gtk4LayerShell.init_for_window(self.win)
            Gtk4LayerShell.set_namespace(self.win, "whisper-voice-hud")
            Gtk4LayerShell.set_layer(self.win, Gtk4LayerShell.Layer.OVERLAY)
            Gtk4LayerShell.set_anchor(self.win, Gtk4LayerShell.Edge.TOP, True)
            Gtk4LayerShell.set_margin(self.win, Gtk4LayerShell.Edge.TOP, 0)
            Gtk4LayerShell.set_exclusive_zone(self.win, -1)
            Gtk4LayerShell.set_keyboard_mode(self.win, Gtk4LayerShell.KeyboardMode.NONE)

        self.area = Gtk.DrawingArea()
        self.area.set_content_width(CANVAS_W)
        self.area.set_content_height(CANVAS_H)
        self.area.set_draw_func(self._on_draw)
        self.win.set_child(self.area)

        motion = Gtk.EventControllerMotion()
        motion.connect("motion", self._on_motion)
        motion.connect("leave", self._on_leave)
        self.area.add_controller(motion)

        click = Gtk.GestureClick()
        click.set_button(1)
        click.connect("pressed", self._on_click)
        self.area.add_controller(click)

        # State
        self.state = "idle"
        self.text = ""
        self.auto_pasted = False
        self.visible = False
        self.closing = False
        self.record_origin = 0.0

        self.show_start = 0.0
        self.hide_start = 0.0
        self.state_start = 0.0
        self.last_frame = 0.0
        self.phase = 0.0

        self.cur_w = 300.0
        self.target_w = 300.0
        self.cur_color = STATE_COLORS["recording"]
        self.target_color = STATE_COLORS["recording"]
        self.cur_alpha = 0.0
        self.cur_y = BASE_TOP_Y - 26.0
        self.pill_rect = (0, 0, 0, 0)
        self._last_region = None
        self.hover_pill = False

        # Live 9-bar waveform history with smooth physics
        self.n_bars = 9
        self.bar_levels = [0.08] * self.n_bars
        self.mic_level = 0.0
        self.last_mic_sample = 0.0

        self.hide_timer_id = None
        self.tick_id = None

        self.font_main = _make_font_desc(13.0, Pango.Weight.SEMIBOLD)
        self.font_sub = _make_font_desc(12.6, Pango.Weight.MEDIUM)
        self.font_timer = _make_font_desc(13.0, Pango.Weight.SEMIBOLD, "JetBrains Mono, Adwaita Mono, Monospace")
        self.font_chip = _make_font_desc(10.3, Pango.Weight.BOLD)

        self._dummy_surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, 1, 1)
        self._dummy_cr = cairo.Context(self._dummy_surface)

    def _measure_text(self, text, font_desc):
        layout = PangoCairo.create_layout(self._dummy_cr)
        layout.set_font_description(font_desc)
        layout.set_text(text, -1)
        return layout.get_pixel_size()

    def _compute_target_width(self):
        if self.state == "recording":
            return 288.0
        elif self.state == "transcribing":
            tw, _ = self._measure_text("Transcribing...", self.font_main)
            return max(196.0, min(MAX_PILL_W, 48 + tw + 24))
        elif self.state == "polishing":
            tw, _ = self._measure_text("Polishing...", self.font_main)
            return max(184.0, min(MAX_PILL_W, 48 + tw + 24))
        elif self.state == "success":
            chip = "Pasted" if self.auto_pasted else "Copied"
            cw, _ = self._measure_text(chip, self.font_chip)
            snippet = _clean_snippet(self.text, 42) or "No speech detected"
            tw, _ = self._measure_text(snippet, self.font_sub)
            return max(268.0, min(MAX_PILL_W, 46 + (cw + 14) + 10 + tw + 26))
        else:  # error
            msg = _clean_snippet(self.text, 48) or "Error"
            tw, _ = self._measure_text(msg, self.font_main)
            return max(250.0, min(MAX_PILL_W, 48 + tw + 24))

    def _cancel_hide_timer(self):
        if self.hide_timer_id is not None:
            GLib.source_remove(self.hide_timer_id)
            self.hide_timer_id = None

    def _ensure_ticking(self):
        if self.tick_id is None:
            self.last_frame = time.monotonic()
            self.tick_id = self.area.add_tick_callback(self._on_tick)

    def _stop_ticking(self):
        if self.tick_id is not None:
            self.area.remove_tick_callback(self.tick_id)
            self.tick_id = None

    def _update_input_region(self, x, y, w, h):
        rx = int(max(0, math.floor(x)))
        ry = int(max(0, math.floor(y)))
        rw = int(max(0, math.ceil(w)))
        rh = int(max(0, math.ceil(h)))
        sig = (rx, ry, rw, rh)
        if sig == self._last_region:
            return
        self._last_region = sig
        native = self.win.get_native()
        if not native:
            return
        surface = native.get_surface()
        if not surface:
            return
        try:
            region = cairo.Region(cairo.RectangleInt(rx, ry, rw, rh))
            surface.set_input_region(region)
        except Exception:
            pass

    def _on_motion(self, _ctrl, x, y):
        self.hover_pill = (
            self.pill_rect[0] <= x <= self.pill_rect[0] + self.pill_rect[2]
            and self.pill_rect[1] <= y <= self.pill_rect[1] + self.pill_rect[3]
        )
        self.area.set_cursor_from_name("pointer" if self.hover_pill else "default")

    def _on_leave(self, _ctrl):
        self.hover_pill = False
        self.area.set_cursor_from_name("default")

    def _on_click(self, _gesture, _n_press, x, y):
        if self.closing or not self.visible:
            return
        if (
            self.pill_rect[0] <= x <= self.pill_rect[0] + self.pill_rect[2]
            and self.pill_rect[1] <= y <= self.pill_rect[1] + self.pill_rect[3]
        ):
            _emit_event("click")

    def _enter_if_needed(self, new_w):
        now = time.monotonic()
        if not self.visible or self.closing:
            was_closed = not self.visible
            self.visible = True
            self.closing = False
            self.show_start = now
            if was_closed:
                self.cur_w = max(MIN_PILL_W * 0.85, new_w * 0.86)
                self.cur_color = self.target_color
                self.cur_alpha = 0.0
                self.cur_y = BASE_TOP_Y - 26.0
            self.win.set_visible(True)
            self.win.present()
        self._ensure_ticking()
        self.area.queue_draw()

    def show_recording(self, elapsed_sec=0.0):
        self._cancel_hide_timer()
        now = time.monotonic()
        already_recording = self.visible and not self.closing and self.state == "recording"

        self.state = "recording"
        self.target_color = STATE_COLORS["recording"]
        self.target_w = self._compute_target_width()
        # Sync monotonic timer origin cleanly without jarring jumps
        if not already_recording:
            self.state_start = now
            self.record_origin = now - max(0.0, float(elapsed_sec))
        else:
            drifted = abs((now - self.record_origin) - float(elapsed_sec))
            if drifted > 1.2:
                self.record_origin = now - max(0.0, float(elapsed_sec))

        self._enter_if_needed(self.target_w)

    def show_transcribing(self):
        self._cancel_hide_timer()
        self.state = "transcribing"
        self.state_start = time.monotonic()
        self.target_color = STATE_COLORS["transcribing"]
        self.target_w = self._compute_target_width()
        self._enter_if_needed(self.target_w)

    def show_polishing(self):
        self._cancel_hide_timer()
        self.state = "polishing"
        self.state_start = time.monotonic()
        self.target_color = STATE_COLORS["polishing"]
        self.target_w = self._compute_target_width()
        self._enter_if_needed(self.target_w)

    def show_success(self, snippet, auto_pasted=False, duration_ms=2900):
        self._cancel_hide_timer()
        self.state = "success"
        self.state_start = time.monotonic()
        self.text = snippet or ""
        self.auto_pasted = bool(auto_pasted)
        self.target_color = STATE_COLORS["success"]
        self.target_w = self._compute_target_width()
        self._enter_if_needed(self.target_w)
        self.hide_timer_id = GLib.timeout_add(max(800, int(duration_ms)), self._auto_hide_cb)

    def show_error(self, err_msg, duration_ms=4200):
        self._cancel_hide_timer()
        self.state = "error"
        self.state_start = time.monotonic()
        self.text = err_msg or "Something went wrong"
        self.target_color = STATE_COLORS["error"]
        self.target_w = self._compute_target_width()
        self._enter_if_needed(self.target_w)
        self.hide_timer_id = GLib.timeout_add(max(1000, int(duration_ms)), self._auto_hide_cb)

    def _auto_hide_cb(self):
        self.hide_timer_id = None
        self.hide()
        return False

    def hide(self):
        self._cancel_hide_timer()
        if not self.visible or self.closing:
            return
        self.closing = True
        self.hide_start = time.monotonic()
        self.hover_pill = False
        self._ensure_ticking()

    def _on_tick(self, _widget, _frame_clock):
        now = time.monotonic()
        dt = min(0.05, max(0.001, now - self.last_frame))
        self.last_frame = now
        self.phase += dt

        # Smooth spring morph of width & accent color
        w_rate = 1.0 - math.exp(-dt * 14.0)
        c_rate = 1.0 - math.exp(-dt * 10.0)
        self.cur_w = _lerp(self.cur_w, self.target_w, w_rate)
        self.cur_color = _lerp_rgb(self.cur_color, self.target_color, c_rate)

        # Sample real mic amplitude ~25 Hz while recording
        if self.state == "recording" and not self.closing:
            if now - self.last_mic_sample >= 0.038:
                self.last_mic_sample = now
                raw = _sample_wav_level()
                # Fast attack, smooth natural release
                atk = 0.65 if raw > self.mic_level else 0.28
                self.mic_level = _lerp(self.mic_level, raw, atk)
            center = (self.n_bars - 1) / 2.0
            for i in range(self.n_bars):
                dist = abs(i - center) / center
                env = 1.0 - 0.55 * (dist ** 1.4)
                shimmer = 0.55 + 0.45 * math.sin(self.phase * 10.5 + i * 1.1)
                idle = 0.14 + 0.09 * math.sin(self.phase * 3.8 + i * 0.75)
                target = max(idle, env * (0.20 + 0.85 * self.mic_level * shimmer))
                rate = 0.52 if target > self.bar_levels[i] else 0.22
                self.bar_levels[i] = _lerp(self.bar_levels[i], target, rate)

        if self.closing:
            t = _clamp((now - self.hide_start) / 0.20)
            ease = _ease_in_cubic(t)
            self.cur_alpha = 1.0 - ease
            self.cur_y = _lerp(BASE_TOP_Y, BASE_TOP_Y - 22.0, ease)
            self.cur_w = _lerp(self.cur_w, self.target_w * 0.90, dt * 8.0)
            if t >= 1.0:
                self.visible = False
                self.closing = False
                self.cur_alpha = 0.0
                self.win.set_visible(False)
                self._stop_ticking()
                return False
        else:
            t = _clamp((now - self.show_start) / 0.28)
            self.cur_alpha = _ease_out_cubic(min(1.0, t * 1.25))
            slide = _ease_out_back(t, overshoot=1.15)
            self.cur_y = _lerp(BASE_TOP_Y - 26.0, BASE_TOP_Y, slide)

        self.area.queue_draw()
        return True

    def _draw_text(self, cr, text, x, y, font_desc, color_rgba, max_width=None):
        layout = PangoCairo.create_layout(cr)
        layout.set_font_description(font_desc)
        layout.set_text(text, -1)
        if max_width is not None and max_width > 10:
            layout.set_width(int(max_width * Pango.SCALE))
            layout.set_ellipsize(Pango.EllipsizeMode.END)
            layout.set_single_paragraph_mode(True)
        tw, th = layout.get_pixel_size()
        cr.save()
        cr.set_source_rgba(*color_rgba)
        cr.move_to(x, y - th / 2.0)
        PangoCairo.show_layout(cr, layout)
        cr.restore()
        return tw

    def _draw_shadow_and_glass(self, cr, x, y, w, h, r, alpha, color):
        # Soft multi-layer ambient drop shadow
        for i in range(6, 0, -1):
            spread = i * 2.4
            dy = 2.0 + i * 1.5
            sa = (0.058 / (1.0 + i * 0.35)) * alpha
            _rounded_rect(cr, x - spread * 0.65, y + dy - spread * 0.35, w + spread * 1.3, h + spread * 0.9, r + spread * 0.5)
            cr.set_source_rgba(0.0, 0.0, 0.0, sa)
            cr.fill()

        # Subtle state-tinted outer halo
        pulse = 0.80 + 0.20 * math.sin(self.phase * (4.0 if self.state == "recording" else 2.8))
        halo_alpha = (0.12 if self.state == "recording" else 0.08) * pulse * alpha
        for i in (1, 2):
            sp = i * 3.4
            _rounded_rect(cr, x - sp, y - sp * 0.6 + 1.0, w + sp * 2, h + sp * 1.4, r + sp)
            cr.set_source_rgba(color[0], color[1], color[2], halo_alpha / i)
            cr.fill()

        # Clipped interior glass layers
        cr.save()
        _rounded_rect(cr, x, y, w, h, r)
        cr.clip()

        bg = cairo.LinearGradient(0, y, 0, y + h)
        bg.add_color_stop_rgba(0.0, 0.115, 0.118, 0.165, 0.95 * alpha)
        bg.add_color_stop_rgba(0.55, 0.070, 0.072, 0.105, 0.96 * alpha)
        bg.add_color_stop_rgba(1.0, 0.048, 0.050, 0.078, 0.97 * alpha)
        cr.set_source(bg)
        cr.rectangle(x, y, w, h)
        cr.fill()

        # Left-side internal ambient glow
        glow = cairo.RadialGradient(x + 28, y + h * 0.5, 2, x + 28, y + h * 0.5, 92)
        glow.add_color_stop_rgba(0.0, color[0], color[1], color[2], 0.26 * alpha)
        glow.add_color_stop_rgba(0.55, color[0], color[1], color[2], 0.07 * alpha)
        glow.add_color_stop_rgba(1.0, color[0], color[1], color[2], 0.0)
        cr.set_source(glow)
        cr.rectangle(x, y, w, h)
        cr.fill()

        # Moving sheen during transcription or AI polishing
        if self.state in ("transcribing", "polishing"):
            sweep_pos = ((self.phase * 0.72) % 1.6) - 0.3
            sx = x + sweep_pos * w
            sheen = cairo.LinearGradient(sx - 56, 0, sx + 56, 0)
            sheen.add_color_stop_rgba(0.0, 1.0, 1.0, 1.0, 0.0)
            if self.state == "polishing":
                sheen.add_color_stop_rgba(0.5, 0.88, 0.80, 1.0, 0.11 * alpha)
            else:
                sheen.add_color_stop_rgba(0.5, 1.0, 0.95, 0.78, 0.09 * alpha)
            sheen.add_color_stop_rgba(1.0, 1.0, 1.0, 1.0, 0.0)
            cr.set_source(sheen)
            cr.rectangle(x, y, w, h)
            cr.fill()

        # Top glass specular sheen
        top_shine = cairo.LinearGradient(0, y, 0, y + h * 0.45)
        top_shine.add_color_stop_rgba(0.0, 1.0, 1.0, 1.0, 0.075 * alpha)
        top_shine.add_color_stop_rgba(1.0, 1.0, 1.0, 1.0, 0.0)
        cr.set_source(top_shine)
        cr.rectangle(x, y, w, h * 0.45)
        cr.fill()

        cr.restore()

        # Crisp hairline rim border
        border = cairo.LinearGradient(0, y, 0, y + h)
        border.add_color_stop_rgba(0.0, 1.0, 1.0, 1.0, 0.20 * alpha)
        border.add_color_stop_rgba(0.45, color[0], color[1], color[2], 0.38 * alpha)
        border.add_color_stop_rgba(1.0, color[0], color[1], color[2], 0.24 * alpha)
        _rounded_rect(cr, x + 0.5, y + 0.5, w - 1.0, h - 1.0, r - 0.5)
        cr.set_source(border)
        cr.set_line_width(1.1)
        cr.stroke()

    def _draw_rec_dot(self, cr, cx, cy, alpha, color):
        """Pulsing ruby-red recording dot with concentric radar halo."""
        ring_p = (self.phase * 1.1) % 1.0
        ring_r = 5.5 + ring_p * 9.5
        ring_a = (1.0 - ring_p) * 0.48 * alpha
        cr.new_path()
        cr.arc(cx, cy, ring_r, 0, 2.0 * math.pi)
        cr.set_source_rgba(color[0], color[1], color[2], ring_a)
        cr.set_line_width(1.6)
        cr.stroke()

        # Core dot
        core_r = 5.2 + 0.6 * math.sin(self.phase * 6.0)
        cr.new_path()
        cr.arc(cx, cy, core_r, 0, 2.0 * math.pi)
        cr.set_source_rgba(color[0], color[1], color[2], 0.98 * alpha)
        cr.fill()

        # Tiny specular glint
        cr.new_path()
        cr.arc(cx - 1.6, cy - 1.6, 1.4, 0, 2.0 * math.pi)
        cr.set_source_rgba(1.0, 0.85, 0.85, 0.55 * alpha)
        cr.fill()

    def _draw_live_waveform(self, cr, start_x, cy, alpha, color):
        bar_w = 3.0
        gap = 3.4
        for i in range(self.n_bars):
            bx = start_x + i * (bar_w + gap)
            lvl = self.bar_levels[i]
            bh = 4.0 + lvl * 21.0
            mix = abs(i - (self.n_bars - 1) / 2.0) / ((self.n_bars - 1) / 2.0)
            rgb = _lerp_rgb((1.0, 0.48, 0.44), color, mix * 0.8)
            _rounded_rect(cr, bx, cy - bh / 2.0, bar_w, bh, bar_w / 2.0)
            cr.set_source_rgba(rgb[0], rgb[1], rgb[2], (0.55 + 0.45 * lvl) * alpha)
            cr.fill()
        return start_x + self.n_bars * bar_w + (self.n_bars - 1) * gap

    def _draw_spinner(self, cr, cx, cy, alpha, color):
        cr.new_path()
        cr.arc(cx, cy, 9.2, 0, 2.0 * math.pi)
        cr.set_source_rgba(color[0], color[1], color[2], 0.18 * alpha)
        cr.set_line_width(2.2)
        cr.stroke()

        angle = self.phase * 5.2
        cr.new_path()
        cr.set_line_cap(cairo.LINE_CAP_ROUND)
        cr.arc(cx, cy, 9.2, angle, angle + math.pi * 1.1)
        cr.set_source_rgba(color[0], color[1], color[2], 0.96 * alpha)
        cr.set_line_width(2.4)
        cr.stroke()

    def _draw_checkmark(self, cr, cx, cy, alpha, color):
        t = _clamp((time.monotonic() - self.state_start) / 0.34)
        ease = _ease_out_back(t, overshoot=1.4)
        r = 10.5 * max(0.2, min(1.12, ease))

        cr.new_path()
        cr.arc(cx, cy, r, 0, 2.0 * math.pi)
        cr.set_source_rgba(color[0], color[1], color[2], 0.22 * alpha)
        cr.fill()
        cr.new_path()
        cr.arc(cx, cy, r, 0, 2.0 * math.pi)
        cr.set_source_rgba(color[0], color[1], color[2], 0.92 * alpha)
        cr.set_line_width(1.6)
        cr.stroke()

        # Animated stroke check
        p = _clamp((time.monotonic() - self.state_start - 0.08) / 0.24)
        if p > 0:
            p1 = (cx - 4.4, cy + 0.3)
            p2 = (cx - 1.2, cy + 3.6)
            p3 = (cx + 4.8, cy - 3.2)
            cr.save()
            cr.new_path()
            cr.set_line_cap(cairo.LINE_CAP_ROUND)
            cr.set_line_join(cairo.LINE_JOIN_ROUND)
            cr.set_source_rgba(color[0], color[1], color[2], 1.0 * alpha)
            cr.set_line_width(2.2)
            cr.move_to(*p1)
            if p < 0.45:
                k = p / 0.45
                cr.line_to(_lerp(p1[0], p2[0], k), _lerp(p1[1], p2[1], k))
            else:
                cr.line_to(*p2)
                k = (p - 0.45) / 0.55
                cr.line_to(_lerp(p2[0], p3[0], k), _lerp(p2[1], p3[1], k))
            cr.stroke()
            cr.restore()

    def _draw_error_icon(self, cr, cx, cy, alpha, color):
        cr.new_path()
        cr.arc(cx, cy, 10.5, 0, 2.0 * math.pi)
        cr.set_source_rgba(color[0], color[1], color[2], 0.18 * alpha)
        cr.fill()
        cr.new_path()
        cr.arc(cx, cy, 10.5, 0, 2.0 * math.pi)
        cr.set_source_rgba(color[0], color[1], color[2], 0.72 * alpha)
        cr.set_line_width(1.4)
        cr.stroke()

        _rounded_rect(cr, cx - 1.15, cy - 5.2, 2.3, 6.2, 1.1)
        cr.set_source_rgba(color[0], color[1], color[2], 0.98 * alpha)
        cr.fill()
        cr.new_path()
        cr.arc(cx, cy + 3.8, 1.3, 0, 2.0 * math.pi)
        cr.fill()

    def _on_draw(self, _area, cr, width, height):
        cr.set_operator(cairo.OPERATOR_CLEAR)
        cr.paint()
        cr.set_operator(cairo.OPERATOR_OVER)

        alpha = _clamp(self.cur_alpha)
        if alpha <= 0.005:
            return

        pw = self.cur_w
        ph = PILL_H
        px = (width - pw) / 2.0
        py = self.cur_y
        pr = ph / 2.0
        cy = py + ph / 2.0
        color = self.cur_color

        self.pill_rect = (px, py, pw, ph)
        self._update_input_region(px - 2, py - 2, pw + 4, ph + 4)

        self._draw_shadow_and_glass(cr, px, py, pw, ph, pr, alpha, color)

        if self.state == "recording":
            self._draw_rec_dot(cr, px + 26, cy, alpha, color)
            wf_end = self._draw_live_waveform(cr, px + 48, cy, alpha, color)

            elapsed = max(0.0, time.monotonic() - self.record_origin)
            mins = int(elapsed) // 60
            secs = int(elapsed) % 60
            timer_str = f"{mins:02d}:{secs:02d}"
            self._draw_text(
                cr,
                timer_str,
                wf_end + 14,
                cy,
                self.font_timer,
                (0.96, 0.97, 0.99, 0.96 * alpha),
            )

            # Subtle keycap hint pill on the right
            chip_txt = "Right Ctrl"
            cw, _ = self._measure_text(chip_txt, self.font_chip)
            chip_w = cw + 16
            chip_h = 24
            chip_x = px + pw - 12 - chip_w
            chip_y = cy - chip_h / 2.0
            _rounded_rect(cr, chip_x, chip_y, chip_w, chip_h, chip_h / 2.0)
            cr.set_source_rgba(1.0, 1.0, 1.0, 0.08 * alpha)
            cr.fill()
            _rounded_rect(cr, chip_x + 0.5, chip_y + 0.5, chip_w - 1.0, chip_h - 1.0, chip_h / 2.0 - 0.5)
            cr.set_source_rgba(1.0, 1.0, 1.0, 0.14 * alpha)
            cr.set_line_width(1.0)
            cr.stroke()
            self._draw_text(
                cr,
                chip_txt,
                chip_x + 8,
                cy,
                self.font_chip,
                (0.82, 0.85, 0.92, 0.88 * alpha),
            )

        elif self.state == "transcribing":
            self._draw_spinner(cr, px + 26, cy, alpha, color)
            dots = "." * (int(self.phase * 2.5) % 4)
            self._draw_text(
                cr,
                f"Transcribing{dots}",
                px + 48,
                cy,
                self.font_main,
                (1.0, 0.93, 0.72, 0.96 * alpha),
            )

        elif self.state == "polishing":
            self._draw_spinner(cr, px + 26, cy, alpha, color)
            dots = "." * (int(self.phase * 2.5) % 4)
            self._draw_text(
                cr,
                f"Polishing{dots}",
                px + 48,
                cy,
                self.font_main,
                (0.90, 0.84, 1.0, 0.96 * alpha),
            )

        elif self.state == "success":
            self._draw_checkmark(cr, px + 26, cy, alpha, color)
            chip = "Pasted" if self.auto_pasted else "Copied"
            cw, _ = self._measure_text(chip, self.font_chip)
            chip_x = px + 46
            chip_w = cw + 14
            chip_h = 22
            _rounded_rect(cr, chip_x, cy - chip_h / 2.0, chip_w, chip_h, chip_h / 2.0)
            cr.set_source_rgba(color[0], color[1], color[2], 0.20 * alpha)
            cr.fill()
            self._draw_text(
                cr,
                chip,
                chip_x + 7,
                cy,
                self.font_chip,
                (color[0], color[1], color[2], 0.98 * alpha),
            )

            snippet = _clean_snippet(self.text, 42) or "No speech detected"
            tx = chip_x + chip_w + 10
            max_tw = max(30, px + pw - 20 - tx + 4)
            self._draw_text(
                cr,
                snippet,
                tx,
                cy,
                self.font_sub,
                (0.93, 0.95, 0.99, 0.94 * alpha),
                max_width=max_tw,
            )

        else:  # error
            self._draw_error_icon(cr, px + 26, cy, alpha, color)
            msg = _clean_snippet(self.text, 48) or "Error"
            tx = px + 48
            max_tw = max(30, px + pw - 20 - tx)
            self._draw_text(
                cr,
                msg,
                tx,
                cy,
                self.font_main,
                (1.0, 0.80, 0.78, 0.96 * alpha),
                max_width=max_tw,
            )


def _start_stdin_reader(hud, app):
    def reader():
        try:
            for line in sys.stdin:
                line = line.strip()
                if not line:
                    continue
                try:
                    msg = json.loads(line)
                except Exception:
                    continue
                cmd = msg.get("cmd")
                if cmd == "recording":
                    GLib.idle_add(hud.show_recording, msg.get("elapsed", 0.0))
                elif cmd == "transcribing":
                    GLib.idle_add(hud.show_transcribing)
                elif cmd == "polishing":
                    GLib.idle_add(hud.show_polishing)
                elif cmd == "success":
                    GLib.idle_add(
                        hud.show_success,
                        msg.get("text", ""),
                        msg.get("auto_pasted", False),
                        msg.get("duration_ms", 2900),
                    )
                elif cmd == "error":
                    GLib.idle_add(hud.show_error, msg.get("text", ""), msg.get("duration_ms", 4200))
                elif cmd == "hide":
                    GLib.idle_add(hud.hide)
                elif cmd == "quit":
                    GLib.idle_add(app.quit)
                    return
        except Exception:
            pass
        GLib.idle_add(app.quit)

    t = threading.Thread(target=reader, daemon=True)
    t.start()


def main():
    demo = "--demo" in sys.argv
    app = Gtk.Application(application_id=None)
    failed = [False]

    def on_activate(gtk_app):
        if Gdk.Display.get_default() is None:
            print("[Whisper HUD] No graphical display available (DISPLAY/WAYLAND_DISPLAY unset).", file=sys.stderr, flush=True)
            failed[0] = True
            gtk_app.quit()
            return
        try:
            hud = DynamicIslandWhisper(gtk_app)
        except Exception:
            traceback.print_exc(file=sys.stderr)
            failed[0] = True
            gtk_app.quit()
            return
        gtk_app.hold()
        if demo:
            state = "recording"
            for arg in sys.argv[1:]:
                if arg.startswith("--state="):
                    state = arg.split("=", 1)[1]
            if state == "transcribing":
                hud.show_transcribing()
            elif state == "polishing":
                hud.show_polishing()
            elif state == "success":
                hud.show_success("Hello, this is a polished voice transcription.", True, 4500)
            elif state == "error":
                hud.show_error("Please set your Groq API Key in Settings", 4500)
            else:
                hud.show_recording(4)
            GLib.timeout_add(4500, gtk_app.quit)
        else:
            _start_stdin_reader(hud, gtk_app)
            _emit_event("ready")

    app.connect("activate", on_activate)
    app.run([])
    if failed[0]:
        sys.exit(1)


if __name__ == "__main__":
    main()
