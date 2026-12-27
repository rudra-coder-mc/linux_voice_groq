#!/usr/bin/env python3
"""
Modern native Wayland GTK 4 + Libadwaita dashboard for Whisper Voice Typing.

Visual sibling to Voice Reader (clipboard-tts/dashboard_ui.py), sharing the
same obsidian-glass cards, pill controls, native switches, and floating dock,
distinguished by a violet + coral-rose Speech-to-Text palette.

Communicates with whisper_app.py using line-delimited JSON on stdin/stdout.
"""

import sys
import traceback

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from pathlib import Path

from gi.repository import Adw, Gdk, Gio, GLib, Gtk, Pango

from whisper_typing.models import (
    POLISH_MODELS,
    WHISPER_MODELS,
)
from whisper_typing.models import POLISH_STYLE_OPTIONS as POLISH_STYLES
from whisper_typing.ui.hud_common import emit_event as _emit
from whisper_typing.ui.hud_common import start_json_stdin_reader

CSS_PATH = Path(__file__).resolve().parent / "style.css"




def _make_card(padding_h=16, padding_v=14, solid=False, spacing=10):
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
    box.add_css_class("stt-card-solid" if solid else "stt-card")
    inner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=spacing)
    inner.set_margin_start(padding_h)
    inner.set_margin_end(padding_h)
    inner.set_margin_top(padding_v)
    inner.set_margin_bottom(padding_v)
    box.append(inner)
    return box, inner


def _make_switch_row(title, subtitle, on_change):
    row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
    text_col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1)
    text_col.set_hexpand(True)
    text_col.set_valign(Gtk.Align.CENTER)
    t_lbl = Gtk.Label(label=title, xalign=0)
    t_lbl.add_css_class("stt-setting-title")
    text_col.append(t_lbl)
    if subtitle:
        s_lbl = Gtk.Label(label=subtitle, xalign=0)
        s_lbl.add_css_class("stt-setting-sub")
        s_lbl.set_wrap(True)
        text_col.append(s_lbl)
    row.append(text_col)

    sw = Gtk.Switch()
    sw.add_css_class("stt-switch")
    sw.set_valign(Gtk.Align.CENTER)
    sw.connect("notify::active", on_change)
    row.append(sw)
    return row, sw


class WhisperDashboard:
    def __init__(self, app):
        self.app = app
        self._syncing = False
        self._history = []
        self._config = {}
        self._is_recording = False
        self._polish_model_list = list(POLISH_MODELS)
        self._whisper_model_list = list(WHISPER_MODELS)
        self._style_key_to_idx = {k: i for i, (k, _) in enumerate(POLISH_STYLES)}
        self._style_idx_to_key = {i: k for i, (k, _) in enumerate(POLISH_STYLES)}

        style_mgr = Adw.StyleManager.get_default()
        style_mgr.set_color_scheme(Adw.ColorScheme.FORCE_DARK)

        css = Gtk.CssProvider()
        css.load_from_path(str(CSS_PATH))
        Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(),
            css,
            Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION,
        )

        self.win = Adw.ApplicationWindow(application=app)
        self.win.set_title("Voice Typing")
        self.win.set_icon_name("whisper-voice-typing")
        self.win.set_default_size(980, 680)
        self.win.set_size_request(760, 520)
        self.win.connect("close-request", self._on_close_request)

        # Toast overlay wrapping root
        self.toast_overlay = Adw.ToastOverlay()
        self.win.set_content(self.toast_overlay)

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        root.add_css_class("stt-root")
        self.toast_overlay.set_child(root)

        self._build_header(root)

        self.stack = Gtk.Stack()
        self.stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self.stack.set_transition_duration(180)
        self.stack.set_vexpand(True)
        root.append(self.stack)

        self._build_notepad_page()
        self._build_settings_page()
        self._set_active_page("notepad")

    def _build_header(self, root):
        header = Adw.HeaderBar()
        header.add_css_class("stt-header")
        header.set_show_title(False)

        # Left: brand badge + title + status pill
        left = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        left.set_margin_start(6)

        badge = Gtk.Box()
        badge.add_css_class("stt-brand-icon")
        badge.set_valign(Gtk.Align.CENTER)
        badge_icon = Gtk.Image.new_from_icon_name("audio-input-microphone-symbolic")
        badge_icon.set_pixel_size(16)
        badge_icon.set_halign(Gtk.Align.CENTER)
        badge_icon.set_valign(Gtk.Align.CENTER)
        badge_icon.set_hexpand(True)
        badge_icon.set_vexpand(True)
        badge.append(badge_icon)
        left.append(badge)

        title_col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        title_col.set_valign(Gtk.Align.CENTER)
        t_lbl = Gtk.Label(label="Voice Typing", xalign=0)
        t_lbl.add_css_class("stt-title")
        s_lbl = Gtk.Label(label="Groq Whisper · AI Polish", xalign=0)
        s_lbl.add_css_class("stt-subtitle")
        title_col.append(t_lbl)
        title_col.append(s_lbl)
        left.append(title_col)

        self.status_pill = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=7)
        self.status_pill.add_css_class("stt-status-pill")
        self.status_pill.set_valign(Gtk.Align.CENTER)
        self.status_pill.set_margin_start(8)
        dot = Gtk.Box()
        dot.add_css_class("stt-status-dot")
        dot.set_valign(Gtk.Align.CENTER)
        self.status_lbl = Gtk.Label(label="Ready")
        self.status_pill.append(dot)
        self.status_pill.append(self.status_lbl)
        left.append(self.status_pill)

        header.pack_start(left)

        # Center: pill tab switcher
        tab_strip = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=2)
        tab_strip.add_css_class("stt-tab-strip")
        tab_strip.set_valign(Gtk.Align.CENTER)

        self.tab_notepad_btn = Gtk.Button(label="Notepad")
        self.tab_notepad_btn.add_css_class("stt-tab-btn")
        self.tab_notepad_btn.connect("clicked", lambda _b: self._set_active_page("notepad"))
        tab_strip.append(self.tab_notepad_btn)

        self.tab_settings_btn = Gtk.Button(label="Settings")
        self.tab_settings_btn.add_css_class("stt-tab-btn")
        self.tab_settings_btn.connect("clicked", lambda _b: self._set_active_page("settings"))
        tab_strip.append(self.tab_settings_btn)

        header.set_title_widget(tab_strip)

        # Right: shortcut keycap
        right = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        right.set_margin_end(6)

        keycap = Gtk.Label(label="Right Ctrl")
        keycap.add_css_class("stt-keycap")
        keycap.set_valign(Gtk.Align.CENTER)
        keycap.set_tooltip_text("Tap Right Ctrl anywhere to start or stop dictation")
        right.append(keycap)

        header.pack_end(right)
        root.append(header)

    def _set_active_page(self, page):
        self.stack.set_visible_child_name(page)
        if page == "notepad":
            self.tab_notepad_btn.add_css_class("active")
            self.tab_settings_btn.remove_css_class("active")
        else:
            self.tab_settings_btn.add_css_class("active")
            self.tab_notepad_btn.remove_css_class("active")

    def _build_notepad_page(self):
        body = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=16)
        body.set_margin_start(18)
        body.set_margin_end(18)
        body.set_margin_top(10)
        body.set_margin_bottom(18)
        body.set_vexpand(True)

        # ── Left column: Transcript editor card + floating action dock ──
        left_col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        left_col.set_hexpand(True)
        left_col.set_vexpand(True)
        body.append(left_col)

        editor_card, editor_inner = _make_card(padding_h=18, padding_v=14, solid=True)
        editor_card.set_vexpand(True)
        editor_inner.set_vexpand(True)
        left_col.append(editor_card)

        cap_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        cap_lbl = Gtk.Label(label="VOICE NOTEPAD", xalign=0)
        cap_lbl.add_css_class("stt-section-label")
        cap_lbl.set_hexpand(True)
        cap_row.append(cap_lbl)

        self.word_lbl = Gtk.Label(label="0 words · 0 chars", xalign=1)
        self.word_lbl.add_css_class("stt-meta-label")
        cap_row.append(self.word_lbl)

        clear_btn = Gtk.Button(label="Clear")
        clear_btn.add_css_class("stt-btn-ghost")
        clear_btn.connect("clicked", self._on_clear_clicked)
        cap_row.append(clear_btn)
        editor_inner.append(cap_row)

        div = Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL)
        div.add_css_class("stt-divider")
        editor_inner.append(div)

        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.set_vexpand(True)
        scroll.set_hexpand(True)
        scroll.add_css_class("stt-editor-scroll")

        self.text_view = Gtk.TextView()
        self.text_view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        self.text_view.set_top_margin(10)
        self.text_view.set_bottom_margin(12)
        self.text_view.set_left_margin(4)
        self.text_view.set_right_margin(10)
        self.text_view.set_pixels_above_lines(2)
        self.text_view.set_pixels_below_lines(6)
        self.text_view.set_pixels_inside_wrap(3)
        self.text_view.add_css_class("stt-editor")
        self.text_buf = self.text_view.get_buffer()
        self.text_buf.connect("changed", self._on_editor_changed)
        scroll.set_child(self.text_view)
        editor_inner.append(scroll)

        # Floating bottom action dock
        dock = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        dock.add_css_class("stt-dock")
        dock.set_hexpand(True)
        left_col.append(dock)

        self.btn_record = Gtk.Button()
        self.btn_record.add_css_class("stt-btn-primary")
        rec_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=7)
        self.rec_icon = Gtk.Image.new_from_icon_name("audio-input-microphone-symbolic")
        self.rec_icon.set_pixel_size(14)
        self.rec_lbl = Gtk.Label(label="Start Recording")
        rec_box.append(self.rec_icon)
        rec_box.append(self.rec_lbl)
        self.btn_record.set_child(rec_box)
        self.btn_record.connect("clicked", lambda _b: _emit("toggle_recording"))
        dock.append(self.btn_record)

        btn_copy_all = Gtk.Button()
        btn_copy_all.add_css_class("stt-btn-soft")
        cp_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        cp_icon = Gtk.Image.new_from_icon_name("edit-copy-symbolic")
        cp_icon.set_pixel_size(13)
        cp_box.append(cp_icon)
        cp_box.append(Gtk.Label(label="Copy All"))
        btn_copy_all.set_child(cp_box)
        btn_copy_all.connect("clicked", self._on_copy_all)
        dock.append(btn_copy_all)

        spacer = Gtk.Box()
        spacer.set_hexpand(True)
        dock.append(spacer)

        vdiv = Gtk.Separator(orientation=Gtk.Orientation.VERTICAL)
        vdiv.add_css_class("stt-vdivider")
        vdiv.set_valign(Gtk.Align.CENTER)
        dock.append(vdiv)

        btn_open_ext = Gtk.Button()
        btn_open_ext.set_icon_name("document-edit-symbolic")
        btn_open_ext.add_css_class("stt-circle-btn")
        btn_open_ext.set_tooltip_text("Open notes file in default editor")
        btn_open_ext.connect("clicked", lambda _b: _emit("open_editor"))
        dock.append(btn_open_ext)

        btn_save = Gtk.Button()
        btn_save.set_icon_name("document-save-symbolic")
        btn_save.add_css_class("stt-circle-btn")
        btn_save.set_tooltip_text("Save notes as...")
        btn_save.connect("clicked", self._on_save_as)
        dock.append(btn_save)

        btn_gear = Gtk.Button()
        btn_gear.set_icon_name("emblem-system-symbolic")
        btn_gear.add_css_class("stt-circle-btn")
        btn_gear.set_tooltip_text("Open Settings")
        btn_gear.connect("clicked", lambda _b: self._set_active_page("settings"))
        dock.append(btn_gear)

        # ── Right column: AI Cleanup quick controls + Recent Dictations ──
        right_col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        right_col.set_size_request(320, -1)
        right_col.set_vexpand(True)
        body.append(right_col)

        # Card 1: AI Cleanup & Pipeline
        ctrl_card, ctrl_inner = _make_card(padding_h=16, padding_v=14, spacing=10)
        right_col.append(ctrl_card)

        ai_lbl = Gtk.Label(label="AI CLEANUP", xalign=0)
        ai_lbl.add_css_class("stt-section-label")
        ctrl_inner.append(ai_lbl)

        self.quick_polish_model_list = Gtk.StringList()
        self.quick_polish_model_dd = Gtk.DropDown(model=self.quick_polish_model_list)
        self.quick_polish_model_dd.add_css_class("stt-dropdown")
        self.quick_polish_model_dd.connect("notify::selected", self._on_quick_polish_model_changed)
        ctrl_inner.append(self.quick_polish_model_dd)

        style_strings = Gtk.StringList.new([lbl for _, lbl in POLISH_STYLES])
        self.quick_style_dd = Gtk.DropDown(model=style_strings)
        self.quick_style_dd.add_css_class("stt-dropdown")
        self.quick_style_dd.connect("notify::selected", self._on_quick_style_changed)
        ctrl_inner.append(self.quick_style_dd)

        ctrl_div = Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL)
        ctrl_div.add_css_class("stt-divider")
        ctrl_div.set_margin_top(2)
        ctrl_div.set_margin_bottom(2)
        ctrl_inner.append(ctrl_div)

        r_ai, self.sw_ai_polish = _make_switch_row(
            "AI Polish (Wispr style)",
            "Fix fillers, stutters & self-corrections",
            self._on_switch_changed,
        )
        ctrl_inner.append(r_ai)

        r_paste, self.sw_auto_paste = _make_switch_row(
            "Direct Auto-Paste",
            "Simulate Ctrl+V into active window",
            self._on_switch_changed,
        )
        ctrl_inner.append(r_paste)

        r_comp, self.sw_compress = _make_switch_row(
            "FFmpeg Compression",
            "8x–10x smaller upload for faster speed",
            self._on_switch_changed,
        )
        ctrl_inner.append(r_comp)

        # Card 2: Recent Dictations
        hist_card, hist_inner = _make_card(padding_h=16, padding_v=14, spacing=8)
        hist_card.set_vexpand(True)
        hist_inner.set_vexpand(True)
        right_col.append(hist_card)

        hist_hdr = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        h_lbl = Gtk.Label(label="RECENT DICTATIONS", xalign=0)
        h_lbl.add_css_class("stt-section-label")
        h_lbl.set_hexpand(True)
        hist_hdr.append(h_lbl)
        hint_lbl = Gtk.Label(label="Click to copy", xalign=1)
        hint_lbl.add_css_class("stt-meta-label")
        hist_hdr.append(hint_lbl)
        hist_inner.append(hist_hdr)

        hist_scroll = Gtk.ScrolledWindow()
        hist_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        hist_scroll.set_vexpand(True)
        hist_scroll.add_css_class("stt-page-scroll")

        self.hist_list = Gtk.ListBox()
        self.hist_list.set_selection_mode(Gtk.SelectionMode.NONE)
        self.hist_list.add_css_class("stt-history")
        self.hist_list.connect("row-activated", self._on_history_clicked)
        hist_scroll.set_child(self.hist_list)
        hist_inner.append(hist_scroll)

        self.hist_empty = Gtk.Label(label="Your recent voice dictations will appear here.", xalign=0.5)
        self.hist_empty.add_css_class("stt-meta-label")
        self.hist_empty.set_wrap(True)
        self.hist_empty.set_justify(Gtk.Justification.CENTER)
        self.hist_empty.set_margin_top(16)
        hist_inner.append(self.hist_empty)

        self.stack.add_named(body, "notepad")

    def _build_settings_page(self):
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.add_css_class("stt-page-scroll")

        clamp = Adw.Clamp()
        clamp.set_maximum_size(760)
        clamp.set_tightening_threshold(560)
        scroll.set_child(clamp)

        col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        col.set_margin_start(18)
        col.set_margin_end(18)
        col.set_margin_top(12)
        col.set_margin_bottom(24)
        clamp.set_child(col)

        # Card 1: Groq API & Whisper
        api_card, api_inner = _make_card(padding_h=18, padding_v=16, spacing=12)
        col.append(api_card)

        api_hdr = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        api_lbl = Gtk.Label(label="GROQ API & SPEECH MODEL", xalign=0)
        api_lbl.add_css_class("stt-section-label")
        api_lbl.set_hexpand(True)
        api_hdr.append(api_lbl)

        self.api_badge = Gtk.Label(label="")
        self.api_badge.set_visible(False)
        api_hdr.append(self.api_badge)
        api_inner.append(api_hdr)

        key_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        self.api_key_entry = Gtk.PasswordEntry()
        self.api_key_entry.set_show_peek_icon(True)
        self.api_key_entry.set_hexpand(True)
        self.api_key_entry.add_css_class("stt-entry")
        self.api_key_entry.set_property("placeholder-text", "gsk_...")
        self.api_key_entry.connect("changed", self._on_entry_changed)
        key_row.append(self.api_key_entry)

        self.btn_test_key = Gtk.Button(label="Test Key")
        self.btn_test_key.add_css_class("stt-btn-soft")
        self.btn_test_key.connect("clicked", self._on_test_key)
        key_row.append(self.btn_test_key)
        api_inner.append(key_row)

        model_grid = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        wm_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        wm_box.set_hexpand(True)
        wm_lbl = Gtk.Label(label="Whisper Model", xalign=0)
        wm_lbl.add_css_class("stt-meta-label")
        self.whisper_model_dd = Gtk.DropDown(model=Gtk.StringList.new(self._whisper_model_list))
        self.whisper_model_dd.add_css_class("stt-dropdown")
        self.whisper_model_dd.connect("notify::selected", self._on_whisper_model_changed)
        wm_box.append(wm_lbl)
        wm_box.append(self.whisper_model_dd)
        model_grid.append(wm_box)

        lang_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        lang_box.set_size_request(180, -1)
        lang_lbl = Gtk.Label(label="Language (blank = auto)", xalign=0)
        lang_lbl.add_css_class("stt-meta-label")
        self.lang_entry = Gtk.Entry()
        self.lang_entry.add_css_class("stt-entry")
        self.lang_entry.set_placeholder_text("auto (e.g. en)")
        self.lang_entry.connect("changed", self._on_entry_changed)
        lang_box.append(lang_lbl)
        lang_box.append(self.lang_entry)
        model_grid.append(lang_box)
        api_inner.append(model_grid)

        # Card 2: AI Transcript Polishing
        pol_card, pol_inner = _make_card(padding_h=18, padding_v=16, spacing=12)
        col.append(pol_card)

        pol_lbl = Gtk.Label(label="AI TRANSCRIPT POLISHING", xalign=0)
        pol_lbl.add_css_class("stt-section-label")
        pol_inner.append(pol_lbl)

        pm_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        pm_lbl = Gtk.Label(label="Custom Cleanup Model ID (leave as one of the presets or type any Groq chat model)", xalign=0)
        pm_lbl.add_css_class("stt-meta-label")
        self.polish_model_entry = Gtk.Entry()
        self.polish_model_entry.add_css_class("stt-entry")
        self.polish_model_entry.set_placeholder_text("qwen/qwen3.8-27b")
        self.polish_model_entry.connect("changed", self._on_polish_model_entry_changed)
        pm_box.append(pm_lbl)
        pm_box.append(self.polish_model_entry)
        pol_inner.append(pm_box)

        voc_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        voc_lbl = Gtk.Label(label="Custom Vocabulary / Preferred Spellings (comma-separated)", xalign=0)
        voc_lbl.add_css_class("stt-meta-label")
        self.vocab_entry = Gtk.Entry()
        self.vocab_entry.add_css_class("stt-entry")
        self.vocab_entry.set_placeholder_text("Groq, Whisper, Qwen, GPT-OSS, FFmpeg, Wispr Flow")
        self.vocab_entry.connect("changed", self._on_entry_changed)
        voc_box.append(voc_lbl)
        voc_box.append(self.vocab_entry)
        pol_inner.append(voc_box)

        ex_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        ex_lbl = Gtk.Label(label="Extra Rule (optional)", xalign=0)
        ex_lbl.add_css_class("stt-meta-label")
        self.extra_entry = Gtk.Entry()
        self.extra_entry.add_css_class("stt-entry")
        self.extra_entry.set_placeholder_text("e.g. Prefer short sentences and plain ASCII punctuation.")
        self.extra_entry.connect("changed", self._on_entry_changed)
        ex_box.append(ex_lbl)
        ex_box.append(self.extra_entry)
        pol_inner.append(ex_box)

        pol_note = Gtk.Label(
            label="Falls back safely to the raw Whisper transcript if the cleanup request fails or times out.",
            xalign=0,
        )
        pol_note.add_css_class("stt-setting-sub")
        pol_note.set_wrap(True)
        pol_inner.append(pol_note)

        # Card 3: Automation & Permissions
        auto_card, auto_inner = _make_card(padding_h=18, padding_v=16, spacing=12)
        col.append(auto_card)

        auto_lbl = Gtk.Label(label="AUTOMATION & PERMISSIONS", xalign=0)
        auto_lbl.add_css_class("stt-section-label")
        auto_inner.append(auto_lbl)

        r_clip, self.sw_copy_clip = _make_switch_row(
            "Copy to Wayland Clipboard",
            "Always copy finished text using wl-copy",
            self._on_switch_changed,
        )
        auto_inner.append(r_clip)

        r_notes, self.sw_save_notes = _make_switch_row(
            "Save to Voice Notes File",
            "Append every dictation to ~/Desktop/Voice_Notes.txt",
            self._on_switch_changed,
        )
        auto_inner.append(r_notes)

        r_pop, self.sw_popup = _make_switch_row(
            "Show Window After Dictation",
            "Bring this notepad window forward on each transcription",
            self._on_switch_changed,
        )
        auto_inner.append(r_pop)

        r_snd, self.sw_sounds = _make_switch_row(
            "Sound Feedback",
            "Play subtle chimes when starting, stopping, and finishing",
            self._on_switch_changed,
        )
        auto_inner.append(r_snd)

        div2 = Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL)
        div2.add_css_class("stt-divider")
        div2.set_margin_top(2)
        div2.set_margin_bottom(2)
        auto_inner.append(div2)

        u_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        u_col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        u_col.set_hexpand(True)
        u_title = Gtk.Label(label="Direct Auto-Paste (/dev/uinput)", xalign=0)
        u_title.add_css_class("stt-setting-title")
        self.uinput_sub = Gtk.Label(label="Checking permission status...", xalign=0)
        self.uinput_sub.add_css_class("stt-setting-sub")
        u_col.append(u_title)
        u_col.append(self.uinput_sub)
        u_row.append(u_col)

        self.uinput_badge = Gtk.Label(label="Checking")
        self.uinput_badge.add_css_class("stt-badge-warn")
        self.uinput_badge.set_valign(Gtk.Align.CENTER)
        u_row.append(self.uinput_badge)

        self.btn_enable_uinput = Gtk.Button(label="Enable Setup")
        self.btn_enable_uinput.add_css_class("stt-btn-primary")
        self.btn_enable_uinput.set_valign(Gtk.Align.CENTER)
        self.btn_enable_uinput.set_visible(False)
        self.btn_enable_uinput.connect("clicked", lambda _b: _emit("enable_autopaste"))
        u_row.append(self.btn_enable_uinput)
        auto_inner.append(u_row)

        self.stack.add_named(scroll, "settings")

    # ── State & Config Updates from Backend ──

    def apply_init(self, payload):
        self.apply_config(payload.get("config") or {})
        self.apply_text(payload.get("notes_text") or "")
        self.apply_history(payload.get("history") or [])
        self.apply_uinput_status(bool(payload.get("uinput_ok", False)))
        state = payload.get("state") or "ready"
        self.apply_state(state, payload.get("status_text") or "Ready")

    def _rebuild_quick_polish_models(self, current):
        models = list(POLISH_MODELS)
        if current and current not in models:
            models.append(current)
        self._polish_model_list = models
        new_list = Gtk.StringList.new(models)
        self.quick_polish_model_dd.set_model(new_list)
        if current in models:
            self.quick_polish_model_dd.set_selected(models.index(current))

    def apply_config(self, cfg):
        self._syncing = True
        try:
            self._config = dict(cfg)
            self.sw_ai_polish.set_active(bool(cfg.get("ai_polish", True)))
            self.sw_auto_paste.set_active(bool(cfg.get("auto_paste", True)))
            self.sw_compress.set_active(bool(cfg.get("compress_audio", True)))
            self.sw_copy_clip.set_active(bool(cfg.get("copy_to_clipboard", True)))
            self.sw_save_notes.set_active(bool(cfg.get("save_to_notepad_file", True)))
            self.sw_popup.set_active(bool(cfg.get("popup_notepad_on_transcribe", False)))
            self.sw_sounds.set_active(bool(cfg.get("sound_effects", True)))

            pm = (cfg.get("polish_model") or "qwen/qwen3.8-27b").strip()
            self._rebuild_quick_polish_models(pm)
            if self.polish_model_entry.get_text() != pm:
                self.polish_model_entry.set_text(pm)

            style_key = cfg.get("polish_style") or "clean"
            self.quick_style_dd.set_selected(self._style_key_to_idx.get(style_key, 0))

            wm = (cfg.get("model") or "whisper-large-v3-turbo").strip()
            if wm not in self._whisper_model_list:
                self._whisper_model_list.append(wm)
                self.whisper_model_dd.set_model(Gtk.StringList.new(self._whisper_model_list))
            self.whisper_model_dd.set_selected(self._whisper_model_list.index(wm))

            api_key = cfg.get("groq_api_key") or ""
            if self.api_key_entry.get_text() != api_key:
                self.api_key_entry.set_text(api_key)

            lang = cfg.get("language") or ""
            if self.lang_entry.get_text() != lang:
                self.lang_entry.set_text(lang)

            vocab = cfg.get("polish_custom_vocab") or ""
            if self.vocab_entry.get_text() != vocab:
                self.vocab_entry.set_text(vocab)

            extra = cfg.get("polish_extra_instructions") or ""
            if self.extra_entry.get_text() != extra:
                self.extra_entry.set_text(extra)

            notes_path = cfg.get("notepad_file_path") or "~/Desktop/Voice_Notes.txt"
            self.sw_save_notes.set_tooltip_text(notes_path)
        finally:
            self._syncing = False

    def apply_text(self, text):
        self._syncing = True
        try:
            self.text_buf.set_text(text or "")
            start_iter = self.text_buf.get_start_iter()
            self.text_buf.place_cursor(start_iter)
            self.text_view.scroll_to_iter(start_iter, 0.0, False, 0.0, 0.0)
            self._update_word_count()
        finally:
            self._syncing = False

    def prepend_note(self, note_entry):
        self._syncing = True
        try:
            start_iter = self.text_buf.get_start_iter()
            self.text_buf.insert(start_iter, note_entry)
            start_iter = self.text_buf.get_start_iter()
            self.text_buf.place_cursor(start_iter)
            self.text_view.scroll_to_iter(start_iter, 0.0, False, 0.0, 0.0)
            self._update_word_count()
        finally:
            self._syncing = False

    def append_note(self, note_entry):
        self.prepend_note(note_entry)

    def apply_history(self, items):
        self._history = list(items or [])
        while True:
            row = self.hist_list.get_first_child()
            if row is None:
                break
            self.hist_list.remove(row)

        self.hist_empty.set_visible(len(self._history) == 0)
        for item in self._history:
            row = Gtk.ListBoxRow()
            row._dictation_text = item.get("text") or ""
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)

            top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            ts = Gtk.Label(label=item.get("time") or "", xalign=0)
            ts.add_css_class("stt-hist-time")
            top.append(ts)
            if item.get("polished"):
                b = Gtk.Label(label="AI", xalign=0)
                b.add_css_class("stt-hist-badge")
                top.append(b)
            box.append(top)

            preview = " ".join((item.get("text") or "").split())
            if len(preview) > 90:
                preview = preview[:87] + "…"
            p_lbl = Gtk.Label(label=preview, xalign=0)
            p_lbl.add_css_class("stt-hist-preview")
            p_lbl.set_wrap(True)
            p_lbl.set_lines(2)
            p_lbl.set_ellipsize(Pango.EllipsizeMode.END)
            box.append(p_lbl)

            row.set_child(box)
            self.hist_list.append(row)

    def apply_state(self, state, label=""):
        for cls in (
            "stt-status-recording",
            "stt-status-transcribing",
            "stt-status-polishing",
            "stt-status-success",
            "stt-status-error",
        ):
            self.status_pill.remove_css_class(cls)

        self._is_recording = state == "recording"
        if state == "recording":
            self.status_pill.add_css_class("stt-status-recording")
            self.status_lbl.set_text(label or "Recording...")
            self.btn_record.add_css_class("stt-btn-recording")
            self.rec_icon.set_from_icon_name("media-playback-stop-symbolic")
            self.rec_lbl.set_text(label or "Stop Recording")
        elif state == "transcribing":
            self.status_pill.add_css_class("stt-status-transcribing")
            self.status_lbl.set_text(label or "Transcribing...")
            self.btn_record.remove_css_class("stt-btn-recording")
            self.rec_icon.set_from_icon_name("audio-input-microphone-symbolic")
            self.rec_lbl.set_text("Start Recording")
        elif state == "polishing":
            self.status_pill.add_css_class("stt-status-polishing")
            self.status_lbl.set_text(label or "Polishing...")
            self.btn_record.remove_css_class("stt-btn-recording")
            self.rec_icon.set_from_icon_name("audio-input-microphone-symbolic")
            self.rec_lbl.set_text("Start Recording")
        elif state == "success":
            self.status_pill.add_css_class("stt-status-success")
            self.status_lbl.set_text(label or "Ready")
            self.btn_record.remove_css_class("stt-btn-recording")
            self.rec_icon.set_from_icon_name("audio-input-microphone-symbolic")
            self.rec_lbl.set_text("Start Recording")
        elif state == "error":
            self.status_pill.add_css_class("stt-status-error")
            short = (label or "Error").replace("\n", " ")
            if len(short) > 36:
                short = short[:33] + "…"
            self.status_lbl.set_text(short)
            self.btn_record.remove_css_class("stt-btn-recording")
            self.rec_icon.set_from_icon_name("audio-input-microphone-symbolic")
            self.rec_lbl.set_text("Start Recording")
        else:
            self.status_lbl.set_text(label or "Ready")
            self.btn_record.remove_css_class("stt-btn-recording")
            self.rec_icon.set_from_icon_name("audio-input-microphone-symbolic")
            self.rec_lbl.set_text("Start Recording")

    def apply_uinput_status(self, ok):
        self.uinput_badge.remove_css_class("stt-badge-ok")
        self.uinput_badge.remove_css_class("stt-badge-warn")
        if ok:
            self.uinput_badge.set_text("Active")
            self.uinput_badge.add_css_class("stt-badge-ok")
            self.uinput_sub.set_text("Direct paste works automatically when you stop recording.")
            self.btn_enable_uinput.set_visible(False)
        else:
            self.uinput_badge.set_text("Needs Setup")
            self.uinput_badge.add_css_class("stt-badge-warn")
            self.uinput_sub.set_text("Grant one-time /dev/uinput access to paste without Ctrl+V.")
            self.btn_enable_uinput.set_visible(True)

    def apply_api_test_result(self, ok, message):
        self.btn_test_key.set_sensitive(True)
        self.btn_test_key.set_label("Test Key")
        self.api_badge.remove_css_class("stt-badge-ok")
        self.api_badge.remove_css_class("stt-badge-err")
        self.api_badge.set_visible(True)
        if ok:
            self.api_badge.set_text("Valid")
            self.api_badge.add_css_class("stt-badge-ok")
            self.show_toast("Groq API key verified and saved.")
        else:
            self.api_badge.set_text("Invalid")
            self.api_badge.add_css_class("stt-badge-err")
            self.show_toast(message or "API key check failed.")

    def show_toast(self, message, timeout=3):
        toast = Adw.Toast.new(message)
        toast.set_timeout(timeout)
        self.toast_overlay.add_toast(toast)

    def show_window(self, page=None):
        if page in ("notepad", "settings"):
            self._set_active_page(page)
        self.win.set_visible(True)
        self.win.present()
        if (page or "notepad") == "notepad":
            self.text_view.grab_focus()

    def hide_window(self):
        self.win.set_visible(False)

    # ── UI Event Handlers ──

    def _on_close_request(self, _win):
        self.win.set_visible(False)
        return True

    def _get_editor_text(self):
        start, end = self.text_buf.get_bounds()
        return self.text_buf.get_text(start, end, True)

    def _update_word_count(self):
        text = self._get_editor_text()
        words = len(text.split()) if text.strip() else 0
        chars = len(text)
        self.word_lbl.set_text(f"{words} words · {chars} chars")

    def _on_editor_changed(self, _buf):
        self._update_word_count()

    def _emit_config_patch(self, **patch):
        if self._syncing:
            return
        self._config.update(patch)
        _emit("update_config", patch=patch)

    def _on_switch_changed(self, _sw, _param):
        if self._syncing:
            return
        self._emit_config_patch(
            ai_polish=self.sw_ai_polish.get_active(),
            auto_paste=self.sw_auto_paste.get_active(),
            compress_audio=self.sw_compress.get_active(),
            copy_to_clipboard=self.sw_copy_clip.get_active(),
            save_to_notepad_file=self.sw_save_notes.get_active(),
            popup_notepad_on_transcribe=self.sw_popup.get_active(),
            sound_effects=self.sw_sounds.get_active(),
        )

    def _on_quick_polish_model_changed(self, dd, _param):
        if self._syncing:
            return
        idx = dd.get_selected()
        if 0 <= idx < len(self._polish_model_list):
            model = self._polish_model_list[idx]
            self._syncing = True
            self.polish_model_entry.set_text(model)
            self._syncing = False
            self._emit_config_patch(polish_model=model)

    def _on_polish_model_entry_changed(self, entry):
        if self._syncing:
            return
        val = entry.get_text().strip()
        if val:
            self._syncing = True
            if val in self._polish_model_list:
                self.quick_polish_model_dd.set_selected(self._polish_model_list.index(val))
            self._syncing = False
            self._emit_config_patch(polish_model=val)

    def _on_quick_style_changed(self, dd, _param):
        if self._syncing:
            return
        idx = dd.get_selected()
        style = self._style_idx_to_key.get(idx, "clean")
        self._emit_config_patch(polish_style=style)

    def _on_whisper_model_changed(self, dd, _param):
        if self._syncing:
            return
        idx = dd.get_selected()
        if 0 <= idx < len(self._whisper_model_list):
            self._emit_config_patch(model=self._whisper_model_list[idx])

    def _on_entry_changed(self, _entry):
        if self._syncing:
            return
        self._emit_config_patch(
            groq_api_key=self.api_key_entry.get_text().strip(),
            language=self.lang_entry.get_text().strip(),
            polish_custom_vocab=self.vocab_entry.get_text().strip(),
            polish_extra_instructions=self.extra_entry.get_text().strip(),
        )

    def _on_test_key(self, _btn):
        key = self.api_key_entry.get_text().strip()
        if not key:
            self.show_toast("Please enter a Groq API key first.")
            return
        self.btn_test_key.set_sensitive(False)
        self.btn_test_key.set_label("Testing...")
        _emit("test_api_key", key=key)

    def _on_copy_all(self, _btn):
        text = self._get_editor_text()
        if not text.strip():
            self.show_toast("Notepad is empty.")
            return
        _emit("copy_text", text=text)
        self.show_toast("All notepad text copied to clipboard.")

    def _on_history_clicked(self, _lb, row):
        text = getattr(row, "_dictation_text", "")
        if text:
            _emit("copy_text", text=text)
            self.show_toast("Dictation copied to clipboard.")

    def _on_clear_clicked(self, _btn):
        dialog = Adw.AlertDialog.new(
            "Clear Voice Notepad?",
            "This clears the text shown in the window. Your saved notes file is kept intact unless overwritten.",
        )
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("clear", "Clear")
        dialog.set_response_appearance("clear", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_default_response("cancel")
        dialog.set_close_response("cancel")

        def on_resp(dlg, res):
            if dlg.choose_finish(res) == "clear":
                self.apply_text("")
                _emit("clear_text")
                self.show_toast("Notepad cleared.")

        dialog.choose(self.win, None, on_resp)

    def _on_save_as(self, _btn):
        dlg = Gtk.FileDialog()
        dlg.set_title("Save Voice Notes")
        dlg.set_initial_name("Voice_Notes.txt")

        def on_done(dialog, res):
            try:
                gfile = dialog.save_finish(res)
                if gfile:
                    path = gfile.get_path()
                    if path:
                        _emit("save_file", path=path, content=self._get_editor_text())
            except GLib.Error:
                pass

        dlg.save(self.win, None, on_done)


def _start_stdin_reader(dash, app):
    def on_message(msg):
        cmd = msg.get("cmd")
        if cmd == "init":
            GLib.idle_add(dash.apply_init, msg)
        elif cmd == "show":
            GLib.idle_add(dash.show_window, msg.get("page"))
        elif cmd == "hide":
            GLib.idle_add(dash.hide_window)
        elif cmd == "config":
            GLib.idle_add(dash.apply_config, msg.get("config") or {})
        elif cmd == "state":
            GLib.idle_add(dash.apply_state, msg.get("state") or "ready", msg.get("label") or "")
        elif cmd == "set_text":
            GLib.idle_add(dash.apply_text, msg.get("text") or "")
        elif cmd == "prepend_note":
            GLib.idle_add(dash.prepend_note, msg.get("note") or "")
        elif cmd == "append_note":
            GLib.idle_add(dash.append_note, msg.get("note") or "")
        elif cmd == "history":
            GLib.idle_add(dash.apply_history, msg.get("items") or [])
        elif cmd == "uinput_status":
            GLib.idle_add(dash.apply_uinput_status, bool(msg.get("ok", False)))
        elif cmd == "api_test_result":
            GLib.idle_add(dash.apply_api_test_result, bool(msg.get("ok", False)), msg.get("message") or "")
        elif cmd == "toast":
            GLib.idle_add(dash.show_toast, msg.get("message") or "")
        elif cmd == "quit":
            GLib.idle_add(app.quit)
            return True
        return False

    start_json_stdin_reader(on_message, app.quit)

def main():
    demo = "--demo" in sys.argv
    GLib.set_prgname("io.github.whispervoicetyping")
    GLib.set_application_name("Voice Typing")
    app = Adw.Application(
        application_id="io.github.whispervoicetyping",
        flags=Gio.ApplicationFlags.NON_UNIQUE,
    )
    failed = [False]

    def on_activate(adw_app):
        if Gdk.Display.get_default() is None:
            print("[Whisper UI] No graphical display available (DISPLAY/WAYLAND_DISPLAY unset).", file=sys.stderr, flush=True)
            failed[0] = True
            adw_app.quit()
            return
        try:
            dash = WhisperDashboard(adw_app)
        except Exception:
            traceback.print_exc(file=sys.stderr)
            failed[0] = True
            adw_app.quit()
            return
        adw_app.hold()
        if demo:
            dash.apply_init({
                "config": {
                    "groq_api_key": "gsk_demo_key_placeholder",
                    "model": "whisper-large-v3-turbo",
                    "language": "",
                    "auto_paste": True,
                    "copy_to_clipboard": True,
                    "save_to_notepad_file": True,
                    "sound_effects": True,
                    "popup_notepad_on_transcribe": False,
                    "compress_audio": True,
                    "ai_polish": True,
                    "polish_model": "qwen/qwen3.8-27b",
                    "polish_style": "clean",
                    "polish_custom_vocab": "Groq, Whisper, Qwen, GPT-OSS, FFmpeg, Wispr Flow",
                    "polish_extra_instructions": "",
                },
                "notes_text": (
                    "[2026-12-27 10:25:10]\n"
                    "Tell John I will meet him at 4 PM tomorrow at the coffee shop.\n\n"
                    "[2026-12-27 10:26:42]\n"
                    "1. Buy milk and eggs.\n"
                    "2. Send the invoice to Mike.\n"
                    "3. Finish the report before Friday.\n"
                ),
                "history": [
                    {"time": "10:26:42", "text": "1. Buy milk and eggs. 2. Send the invoice to Mike. 3. Finish the report before Friday.", "polished": True},
                    {"time": "10:25:10", "text": "Tell John I will meet him at 4 PM tomorrow at the coffee shop.", "polished": True},
                ],
                "uinput_ok": True,
                "state": "ready",
                "status_text": "Ready",
            })
            dash.show_window("notepad")
        else:
            _start_stdin_reader(dash, adw_app)
            _emit("ready")

    app.connect("activate", on_activate)
    app.run([])
    if failed[0]:
        sys.exit(1)


if __name__ == "__main__":
    main()
