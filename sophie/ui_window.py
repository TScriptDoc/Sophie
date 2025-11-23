# This module contains the main GtkPlayerWindow class.
# This class is now a "controller" that manages the UI
# and delegates all backend work (generation, playback)
# to the respective services.

import os
import sys
import shutil
import tempfile
import threading
from pathlib import Path
from datetime import datetime

import gi  # type: ignore
gi.require_version('Gtk', '4.0')
gi.require_version('Gio', '2.0')
gi.require_version('Adw', '1')
# Import Pango for text ellipsization
from gi.repository import Gtk, GLib, Gio, Adw, Pango # type: ignore

# Local project imports
from . import config
from . import utils
from .exceptions import MissingDependencyError
# Services are now in application.py
from .ui_controls import PlaybackControls 
# SetupManager is in application.py

class GtkPlayerWindow(Adw.ApplicationWindow):
    def __init__(self, *args, **kwargs):
        app = kwargs.pop('application', None)
        super().__init__(application=app, title="Sophie", **kwargs)

        # --- Get services from the main application ---
        self.app = app
        self.generation_service = app.generation_service
        self.playback_service = app.playback_service
        
        # --- UI State ---
        self.current_state = "IDLE"
        self.text_to_read = None
        self.audio_file_mp3 = None # Path to the *current* playable mp3
        
        # --- Use Adw.HeaderBar ---
        header_bar = Adw.HeaderBar()

        self._setup_actions() # Must be before menu creation

        # --- HeaderBar Actions ---
        self.reload_button = Gtk.Button.new_from_icon_name("view-refresh-symbolic")
        self.reload_button.set_tooltip_text("Read new selected text")
        self.reload_button.connect("clicked", self.on_reload_text_and_play)
        header_bar.pack_start(self.reload_button)

        # --- Menu Model ---
        menu_model = Gio.Menu.new()
        
        start_reading_section = Gio.Menu.new()
        start_reading_section.append("Start Reading on Launch", "app.start-reading-on-launch") 
        menu_model.append_section(None, start_reading_section)
        
        main_actions_section = Gio.Menu.new()
        main_actions_section.append("Preferences", "app.preferences")
        main_actions_section.append("Save MP3 as...", "app.download-audio")
        menu_model.append_section(None, main_actions_section)
        
        about_section_menu = Gio.Menu.new()
        about_section_menu.append("About Sophie", "app.about")
        menu_model.append_section(None, about_section_menu)
        
        popover_menu = Gtk.PopoverMenu.new_from_model(menu_model)
        menu_button = Gtk.MenuButton.new()
        menu_button.set_icon_name("open-menu-symbolic")
        menu_button.set_tooltip_text("Menu")
        menu_button.set_popover(popover_menu)
        header_bar.pack_end(menu_button)
        
        # --- UPDATED: Toggle button now launches mini-player ---
        self.show_text_button = Gtk.ToggleButton.new()
        self.show_text_button.set_icon_name("view-reveal-symbolic") # New icon
        self.show_text_button.set_tooltip_text("Toggle Mini-Player Mode")
        self.show_text_button.connect("toggled", self.on_toggle_mini_player_toggled)
        header_bar.pack_end(self.show_text_button)
        
        # --- GSettings (Theme) ---
        try:
            self.gsettings = Gio.Settings.new("org.gnome.desktop.interface")
        except Exception:
            self.gsettings = None

        # --- File Save Dialog ---
        self.save_dialog = Gtk.FileDialog.new()
        self.save_dialog.set_title("Save Audio File")
        filter_mp3 = Gtk.FileFilter.new()
        filter_mp3.set_name("MP3 Audio (*.mp3)")
        filter_mp3.add_mime_type("audio/mpeg")
        filter_mp3.add_pattern("*.mp3")
        filters = Gio.ListStore.new(Gtk.FileFilter)
        filters.append(filter_mp3)
        self.save_dialog.set_filters(filters)
        self.save_dialog.set_default_filter(filter_mp3)

        # --- Window properties ---
        self.set_default_size(360, -1)
        self.set_resizable(True) 

        # --- Root Layout (holds header + main) ---
        root_vbox = Gtk.Box.new(Gtk.Orientation.VERTICAL, 0)
        root_vbox.append(header_bar) 
        self.set_content(root_vbox) 

        # --- Main Layout (VBox) ---
        main_vbox = Gtk.Box.new(Gtk.Orientation.VERTICAL, 10)
        main_vbox.set_margin_top(10)
        main_vbox.set_margin_bottom(10)
        main_vbox.set_margin_start(10)
        main_vbox.set_margin_end(10)
        root_vbox.append(main_vbox)

        self.status_label = Gtk.Label(label="Initializing...")
        self.status_label.set_halign(Gtk.Align.FILL)
        self.status_label.set_hexpand(True)
        self.status_label.set_ellipsize(Pango.EllipsizeMode.END)
        main_vbox.append(self.status_label) 

        # --- Text View (NOW ALWAYS VISIBLE) ---
        self.text_buffer = Gtk.TextBuffer.new()
        self.text_view = Gtk.TextView.new_with_buffer(self.text_buffer)
        self.text_view.set_editable(False)
        self.text_view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        self.text_view.set_left_margin(5); self.text_view.set_right_margin(5)
        self.scrolled_window = Gtk.ScrolledWindow.new()
        self.scrolled_window.set_child(self.text_view)
        self.scrolled_window.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        self.scrolled_window.set_min_content_height(100)
        self.scrolled_window.set_propagate_natural_height(True)
        self.scrolled_window.set_visible(True) # <-- ALWAYS VISIBLE
        main_vbox.append(self.scrolled_window)
        # -----------------------------------

        # --- REFACTORED: Create and add the PlaybackControls ---
        self.controls = PlaybackControls()
        main_vbox.append(self.controls)
        
        # --- Connect signals from the controls to our handler methods ---
        self.controls.cancel_button.connect("clicked", self.on_cancel_generation)
        
        self.controls.slider_value_changed_handler = self.controls.playback_slider.connect(
            "value-changed", self.on_slider_value_changed
        )
        
        self.controls.speed_dropdown.connect("notify::selected-item", self.on_speed_changed)
        self.controls.seek_backward_button.connect("clicked", self.on_seek_backward)
        self.controls.play_pause_button.connect("clicked", self.on_toggle_play_pause)
        self.controls.seek_forward_button.connect("clicked", self.on_seek_forward)
        
        # --- Final Setup ---
        self.set_ui_state("IDLE")
        if self.gsettings:
            self.apply_color_scheme()
            try:
                self.gsettings.connect("changed::color-scheme", self.on_color_scheme_changed)
            except Exception:
                pass
        self.connect("close-request", self.on_close)
        
    # --- Theme helpers ---
    def on_color_scheme_changed(self, settings, key):
        self.apply_color_scheme()

    def apply_color_scheme(self):
        # ... (same as before)
        if not self.gsettings: return
        try:
            style_manager = Adw.StyleManager.get_default()
            color_scheme_str = self.gsettings.get_string("color-scheme")
            if color_scheme_str == "prefer-dark":
                style_manager.set_color_scheme(Adw.ColorScheme.FORCE_DARK)
            elif color_scheme_str == "prefer-light":
                style_manager.set_color_scheme(Adw.ColorScheme.FORCE_LIGHT)
            else:
                style_manager.set_color_scheme(Adw.ColorScheme.DEFAULT)
        except Exception as e:
            print(f"Warning: Failed to apply color scheme: {e}", file=sys.stderr)
            pass

    # --- UI State Machine ---
    def show_message(self, message):
        self.status_label.set_text(message)

    def set_ui_state(self, state, has_text=False, has_audio=False):
        """
        This is now a wrapper that tells the controls widget to update
        and also manages window-level elements (buttons in the header bar).
        """
        self.current_state = state
        # has_text and has_audio are now local
        has_text = bool(self.text_to_read)
        has_audio = bool(self.audio_file_mp3)
        
        app = self.get_application()
        download_action = app.lookup_action("download-audio")
        
        # 1. Update the controls widget
        self.controls.set_ui_state(state, has_text, has_audio)
        
        # 2. Update window-level widgets
        if state == "IDLE":
            self.reload_button.set_sensitive(True)
            self.show_text_button.set_sensitive(True) # Now always sensitive
            if download_action: download_action.set_enabled(has_audio)
            
        elif state == "INSTALLING" or state == "DOWNLOADING":
            self.reload_button.set_sensitive(False)
            self.show_text_button.set_sensitive(False)
            if download_action: download_action.set_enabled(False)

        elif state == "GENERATING":
            self.reload_button.set_sensitive(False)
            self.show_text_button.set_sensitive(True) # Always sensitive
            if download_action: download_action.set_enabled(False)
        
        elif state == "READY" or state == "PLAYING" or state == "PAUSED":
            self.reload_button.set_sensitive(True)
            self.show_text_button.set_sensitive(True) # Always sensitive
            if download_action: download_action.set_enabled(True)
        
        elif state == "FATAL_ERROR":
            self.reload_button.set_sensitive(False)
            self.show_text_button.set_sensitive(False)
            if download_action: download_action.set_enabled(False)

    # --- Dialog Helpers ---
    def show_error_dialog(self, title, message):
        dialog = Adw.MessageDialog(transient_for=self, heading=title, body=message)
        dialog.add_response("ok", "OK")
        dialog.set_default_response("ok")
        dialog.set_close_response("ok")
        dialog.connect("response", lambda d, r: d.close())
        dialog.present()

    def show_fatal_error(self, message, detail):
        self.set_ui_state("FATAL_ERROR")
        dialog = Adw.MessageDialog(transient_for=self, heading=message, body=str(detail))
        dialog.set_body_use_markup(False)
        dialog.add_response("quit", "Quit")
        dialog.set_default_response("quit")
        dialog.set_close_response("quit")
        dialog.connect("response", lambda d, r: (d.close(), self.get_application().quit() if self.get_application() else None))
        dialog.present()

    # --- Setup logic is now GONE from this file ---

    # --- UI Action Handlers ---
    
    def initial_fetch_and_generate(self):
        """Called by SetupManager when all checks pass."""
        try:
            fetched_text = utils.get_selected_text()
        except MissingDependencyError as e:
            self.show_message(str(e))
            self.set_ui_state("IDLE")
            return False

        if not fetched_text:
            self.show_message("Ready. Select text and press Reload.")
            self.set_ui_state("IDLE")
            return False

        self.text_to_read = fetched_text
        self.text_buffer.set_text(self.text_to_read, -1)
        self.set_ui_state("IDLE")
        self.on_generate_and_play()
        return False

    def on_toggle_mini_player_toggled(self, button):
        """Tells the main application to show or hide the mini-player."""
        is_active = button.get_active()
        self.app.toggle_mini_player(is_active)

    def on_reload_text_and_play(self, widget):
        self.playback_service.stop(silent=True)
        self.generation_service.cancel()
        if self.audio_file_mp3 and self.audio_file_mp3.exists():
            try: self.audio_file_mp3.unlink()
            except Exception: pass
            self.audio_file_mp3 = None
        self.show_message("Fetching new text...")
        try:
            new_text = utils.get_selected_text()
        except MissingDependencyError:
            self.show_fatal_error("xclip Missing", "Please install xclip.")
            return
        if not new_text:
            self.show_message("No text selected. Try again.")
            self.set_ui_state("IDLE")
            return
        self.text_to_read = new_text
        self.text_buffer.set_text(self.text_to_read, -1)
        self.on_generate_and_play()

    def on_generate_and_play(self):
        cleaned_text = self.text_to_read.strip() if self.text_to_read else None
        if not cleaned_text:
            self.show_message("Ready. Select text and press Reload.")
            self.set_ui_state("IDLE")
            return
        
        # --- Tell APP to update UI state ---
        self.app.set_ui_state("GENERATING")
        self.show_message("Generating audio...")
        self.generation_service.generate(cleaned_text, self.show_message, self._on_generation_complete, self._on_generation_error, self._on_generation_cancel)

    def on_cancel_generation(self, widget=None):
        self.show_message("Cancelling...")
        self.generation_service.cancel()
        # This signal comes from controls, so update controls
        self.controls.cancel_button.set_sensitive(False)

    def on_toggle_play_pause(self, widget):
        if not self.playback_service.player_process:
            if self.audio_file_mp3:
                try:
                    # Get speed from *this* window's controls
                    speed = self.controls.speed_dropdown.get_selected_item().get_string().replace("x", "")
                    self.playback_service.play(self.audio_file_mp3, speed)
                    self.app.set_ui_state("PLAYING")
                    self.show_message("Playing...")
                except Exception as e:
                    self.show_error_dialog("Playback Error", f"Could not start MPV: {e}")
            return
        is_paused = self.playback_service.toggle_play_pause()
        self.app.set_ui_state("PAUSED" if is_paused else "PLAYING")
        self.show_message("Paused." if is_paused else "Playing...")

    def on_seek_backward(self, button): 
        self.playback_service.seek(-self.controls.seek_amount, relative=True)
    def on_seek_forward(self, button): 
        self.playback_service.seek(self.controls.seek_amount, relative=True)
    def on_speed_changed(self, d, p):
        item = d.get_selected_item()
        if item: self.playback_service.set_speed(item.get_string().replace("x", ""))
    def on_slider_value_changed(self, slider):
        new_pos = slider.get_value()
        self.playback_service.seek(new_pos, relative=False)
        self.controls.time_pos_label.set_text(utils.format_time(new_pos))

    # --- Service Callbacks ---
    def _on_generation_complete(self, mp3_path):
        self.audio_file_mp3 = Path(mp3_path)
        self.show_message("Playing...")
        try:
            # Get speed from *this* window's controls
            speed = self.controls.speed_dropdown.get_selected_item().get_string().replace("x", "")
            self.playback_service.play(self.audio_file_mp3, speed)
            self.app.set_ui_state("PLAYING")
        except Exception as e:
            self.show_error_dialog("Playback Error", f"Could not start MPV: {e}")

    def _on_generation_error(self, error_message):
        self.app.set_ui_state("IDLE")
        self.show_message("Ready (Previous attempt failed)")
        print(error_message, file=sys.stderr)

        dialog = Adw.MessageDialog(
            transient_for=self,
            heading="Generation Failed",
            body=error_message
        )
        dialog.add_response("ok", "OK")
        dialog.add_response("check_setup", "Check Setup")
        dialog.set_response_appearance("check_setup", Adw.ResponseAppearance.SUGGESTED) 
        dialog.set_default_response("ok")
        dialog.set_close_response("ok")

        def on_response(d, response):
            d.close()
            if response == "check_setup":
                if self.app and self.app.setup_manager:
                    self.app.setup_manager.check_dependencies()

        dialog.connect("response", on_response)
        dialog.present()

    def _on_generation_cancel(self):
        self.show_message("Ready.")
        self.app.set_ui_state("IDLE")
        self.audio_file_mp3 = None

    def _on_playback_position_update(self, pos):
        slider = self.controls.playback_slider
        slider.handler_block(self.controls.slider_value_changed_handler)
        slider.set_value(pos)
        slider.handler_unblock(self.controls.slider_value_changed_handler)
        self.controls.time_pos_label.set_text(utils.format_time(pos))
        
    def _on_playback_duration_update(self, dur):
        self.controls.playback_slider.set_range(0, dur)
        self.controls.time_dur_label.set_text(utils.format_time(dur))
        
    def _on_playback_finished(self):
        self.show_message("Finished.")
        self.app.set_ui_state("READY")
        slider = self.controls.playback_slider
        slider.handler_block(self.controls.slider_value_changed_handler)
        slider.set_value(0)
        slider.handler_unblock(self.controls.slider_value_changed_handler)
        self.controls.time_pos_label.set_text("00:00")

    # --- Menu & Close ---
    def _setup_actions(self):
        app = self.get_application()
        if not app: return
        
        act_dl = Gio.SimpleAction.new("download-audio", None)
        act_dl.connect("activate", self.on_download_audio)
        act_dl.set_enabled(False)
        app.add_action(act_dl)
        
    def on_download_audio(self, action, param):
        if not self.audio_file_mp3 or not self.audio_file_mp3.exists():
            return
        
        self.save_dialog.set_initial_name(f"piper_{datetime.now().strftime('%Y%m%d_%H%M%S')}.mp3")
        self.save_dialog.save(self, None, self._save_dialog_finish, str(self.audio_file_mp3))
        
    def _save_dialog_finish(self, d, res, src):
        try:
            gfile = d.save_finish(res)
            if gfile:
                tgt = Path(gfile.get_path()).with_suffix(".mp3")
                shutil.copyfile(src, tgt)
                self.show_message(f"Saved to {tgt.name}")
        except Exception as e:
            if "cancelled" not in str(e).lower(): self.show_error_dialog("Save Failed", str(e))

    def on_close(self, widget):
        self.playback_service.stop(silent=True)
        self.generation_service.cancel()
        if self.audio_file_mp3 and self.audio_file_mp3.exists():
            try: self.audio_file_mp3.unlink()
            except Exception: pass
        return False