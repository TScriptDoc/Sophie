# This module contains the main TTSPlayerApplication class.
# Its job is to handle application startup, activation (opening the window),
# and shutdown (cleaning up the PID file).

import os
import sys
import tempfile
from pathlib import Path

import gi  # type: ignore
gi.require_version('Gtk', '4.0')
gi.require_version('Gio', '2.0')
gi.require_version('Adw', '1')
from gi.repository import Gtk, GLib, Gio, Adw  # type: ignore

# Local project imports
from . import config 
from .ui_window import GtkPlayerWindow
from .ui_settings import SophieSettingsWindow
from .ui_about import create_about_window 
from .setup_manager import SetupManager
from .ui_miniplayer import MiniPlayerWindow # <-- NEW
from .playback import PlaybackService # <-- NEW
from .generation import GenerationService # <-- NEW
from . import utils # <-- NEW

class TTSPlayerApplication(Adw.Application):
    def __init__(self, pid_file):
        super().__init__(application_id="com.sophie.ttsplayer", flags=Gio.ApplicationFlags.NON_UNIQUE)
        self.win = None
        self.settings_win = None
        self.about_win = None 
        self.mini_player_win = None # <-- NEW
        self.pid_file = pid_file
        self.setup_manager = None 
        
        # --- SERVICES ARE NOW OWNED BY THE APP ---
        self.generation_service = GenerationService()
        self.playback_service = PlaybackService(
            on_position_update=self.on_playback_position_update,
            on_duration_update=self.on_playback_duration_update,
            on_playback_finished=self.on_playback_finished
        )

    def do_startup(self):
        Adw.Application.do_startup(self)

        # --- Preferences Action ---
        action_prefs = Gio.SimpleAction.new("preferences", None)
        action_prefs.connect("activate", self.on_preferences_action)
        self.add_action(action_prefs)
        
        # --- About Action ---
        action_about = Gio.SimpleAction.new("about", None)
        action_about.connect("activate", self.on_show_about)
        self.add_action(action_about)

        # --- "Start Reading" Action (FIX for GVariant bug) ---
        action_toggle_start = config.settings.create_action("start-reading-on-launch")
        self.add_action(action_toggle_start)

        # --- PID File Check ---
        if self.pid_file.exists():
            try:
                old_pid = int(self.pid_file.read_text())
                if os.path.exists(f"/proc/{old_pid}"):
                    print("Another instance is already running. Exiting.", file=sys.stderr)
                    sys.exit(0)
                else:
                    print("Stale PID file found. Overwriting.", file=sys.stderr)
            except Exception as e:
                print(f"Error checking PID file, overwriting: {e}", file=sys.stderr)
        
        try:
            self.pid_file.write_text(str(os.getpid()))
        except Exception as e:
            print(f"Warning: Could not write PID file: {e}", file=sys.stderr)

    def do_activate(self):
        """Called when the application is launched."""
        if not self.win:
            self.win = GtkPlayerWindow(application=self)
        
        if not self.setup_manager:
            self.setup_manager = SetupManager(self.win)

        self.win.present()
        # Start dependency checks *after* window is presented
        GLib.idle_add(self.setup_manager.check_dependencies)
    
    # --- Window Management ---

    def toggle_mini_player(self, is_active):
        """Shows or hides the mini-player."""
        if is_active:
            if not self.mini_player_win:
                self.mini_player_win = MiniPlayerWindow(application=self)
                # Connect signals from its controls
                self.mini_player_win.controls.cancel_button.connect("clicked", self.win.on_cancel_generation)
                self.mini_player_win.controls.slider_value_changed_handler = self.mini_player_win.controls.playback_slider.connect(
                    "value-changed", self.win.on_slider_value_changed
                )
                self.mini_player_win.controls.speed_dropdown.connect("notify::selected-item", self.win.on_speed_changed)
                self.mini_player_win.controls.seek_backward_button.connect("clicked", self.win.on_seek_backward)
                self.mini_player_win.controls.play_pause_button.connect("clicked", self.win.on_toggle_play_pause)
                self.mini_player_win.controls.seek_forward_button.connect("clicked", self.win.on_seek_forward)
                
                # When mini-player closes, un-toggle the button
                self.mini_player_win.connect("close-request", self.on_mini_player_close)
            
            self.mini_player_win.present()
            self.win.hide()
        else:
            if self.mini_player_win:
                self.mini_player_win.destroy()
                self.mini_player_win = None
            self.win.present()

    def on_mini_player_close(self, window):
        """Called when the mini-player's 'X' is clicked."""
        self.mini_player_win = None
        if self.win: # Main window might be destroyed
            self.win.show_text_button.set_active(False) # Un-toggle the button
            self.win.present()
        return False # Allow destroy

    def on_show_about(self, action, param):
        if not self.about_win:
            self.about_win = create_about_window(parent_window=self.win)
            self.about_win.connect("close-request", self.on_about_close) 
        self.about_win.present()

    def on_about_close(self, window):
        self.about_win = None
        return False

    def on_preferences_action(self, action, param):
        if not self.settings_win:
            self.settings_win = SophieSettingsWindow(transient_for=self.win)
            self.settings_win.connect("close-request", self.on_settings_close)
        self.settings_win.present()

    def on_settings_close(self, window):
        self.settings_win = None
        return False

    def do_shutdown(self):
        try:
            if self.pid_file.exists():
                self.pid_file.unlink()
        except Exception as e:
            print(f"Warning: Could not remove PID file: {e}", file=sys.stderr)
        Gtk.Application.do_shutdown(self)

    # --- Global Callbacks (forwarded to *all* windows) ---
    def set_ui_state(self, state, has_text=False, has_audio=False):
        """
        Updates the UI state in *both* windows if they exist.
        """
        if self.win:
            self.win.set_ui_state(state, has_text, has_audio)
        if self.mini_player_win:
            self.mini_player_win.controls.set_ui_state(state, has_text, has_audio)

    def on_playback_position_update(self, pos):
        if self.win:
            self.win._on_playback_position_update(pos)
        if self.mini_player_win:
            # Mini-player also needs to update its slider
            slider = self.mini_player_win.controls.playback_slider
            handler = self.mini_player_win.controls.slider_value_changed_handler
            slider.handler_block(handler)
            slider.set_value(pos)
            slider.handler_unblock(handler)
            self.mini_player_win.controls.time_pos_label.set_text(utils.format_time(pos))

    def on_playback_duration_update(self, dur):
        if self.win:
            self.win._on_playback_duration_update(dur)
        if self.mini_player_win:
            self.mini_player_win.controls.playback_slider.set_range(0, dur)
            self.mini_player_win.controls.time_dur_label.set_text(utils.format_time(dur))

    def on_playback_finished(self):
        if self.win:
            self.win._on_playback_finished()
        if self.mini_player_win:
            slider = self.mini_player_win.controls.playback_slider
            handler = self.mini_player_win.controls.slider_value_changed_handler
            slider.handler_block(handler)
            slider.set_value(0)
            slider.handler_unblock(handler)
            self.mini_player_win.controls.time_pos_label.set_text("00:00")