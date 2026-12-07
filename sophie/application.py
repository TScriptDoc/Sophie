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
gi.require_version('Adw', '1')  # <-- ADD THIS
from gi.repository import Gtk, GLib, Gio, Adw  # type: ignore

# Local project imports
from .ui_window import GtkPlayerWindow
from .ui_settings import SophieSettingsWindow

class TTSPlayerApplication(Adw.Application):
    def __init__(self, pid_file=None):
        app_flags = getattr(
            Gio.ApplicationFlags,
            "DEFAULT_FLAGS",
            Gio.ApplicationFlags.FLAGS_NONE,
        )
        super().__init__(application_id="com.sophie.ttsplayer", flags=app_flags)
        self.win = None
        self.settings_win = None
        self.pid_file = pid_file
        self._remap_source_id = None

    def do_startup(self):
        Adw.Application.do_startup(self)

        action = Gio.SimpleAction.new("preferences", None)
        action.connect("activate", self.on_preferences_action)
        self.add_action(action)

    def _move_window_to_active_workspace(self):
        """
        Brings the existing Sophie window onto the currently active desktop/workspace
        (works on GNOME Wayland/Mutter as well as X11) by unmapping and re-presenting it
        while preserving its current size.
        """
        if not self.win:
            return

        # If a remap is already pending from a rapid repeat keypress, let it finish
        if self._remap_source_id is not None:
            return

        width = self.win.get_width()
        height = self.win.get_height()
        if width > 0 and height > 0:
            self.win.set_default_size(width, height)

        self.hold()
        self.win.set_visible(False)

        def _remap_and_focus():
            self._remap_source_id = None
            try:
                if self.win:
                    self.win.present()
            finally:
                self.release()
            return False

        self._remap_source_id = GLib.timeout_add(50, _remap_and_focus)

    def do_activate(self):
        """Called on initial launch and whenever a second instance activates this app."""
        if not self.win:
            self.win = GtkPlayerWindow(application=self)
            self.win.present()
            # Start dependency checks *after* window is presented
            GLib.idle_add(self.win.check_dependencies)
            return

        # App is already running (e.g., user pressed Ctrl+Alt+X again):
        # 1. Reload selected text FIRST (before focus change can affect selection)
        if self.win.current_state not in ("INSTALLING", "DOWNLOADING", "FATAL_ERROR"):
            self.win.on_reload_text_and_play(None)

        # 2. Move the window to the active workspace/desktop and raise it
        self._move_window_to_active_workspace()
    
    # --- This method is no longer needed ---
    # def on_settings_destroyed(self, widget):
    #    ...

    # --- NEW FIX: Use "close-request" signal ---
    def on_settings_close(self, window, *args):
        """
        Callback when the user tries to close the preferences window.
        We just need to clear our reference to it.
        """
        self.settings_win = None
        return False # Propagate the event (allow the window to hide/close)

    def on_preferences_action(self, action, param):
        """Called when the 'preferences' action is triggered."""

        if not self.settings_win:
            self.settings_win = SophieSettingsWindow(transient_for=self.win)
            
            # --- REMOVED: This was not the right fix ---
            # self.settings_win.set_hide_on_close(False)
            
            # --- REMOVED: This signal wasn't firing reliably ---
            # self.settings_win.connect("destroy", self.on_settings_destroyed)

            # --- THE NEW FIX: Connect to "close-request" ---
            # This signal fires *every time* the user clicks 'X' or presses Esc.
            self.settings_win.connect("close-request", self.on_settings_close)
        
        self.settings_win.present()

    def do_shutdown(self):
        """Called when the application is quitting."""
        Adw.Application.do_shutdown(self)