# sophie/ui_miniplayer.py
# This is the new, separate window for the mini-player.

import gi
gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')
from gi.repository import Gtk, Adw, Gdk

from .ui_controls import PlaybackControls

# --- FIX: Inherit from Gtk.Window, not Adw.Window ---
class MiniPlayerWindow(Gtk.Window):
    """
    A small, floating window that only contains the playback controls.
    """
    def __init__(self, **kwargs):
        super().__init__(**kwargs)

        # Make it a small, borderless, floating window
        self.set_decorated(False)
        # self.set_keep_above(True)
        self.set_default_size(300, -1)
        self.set_resizable(False)

        # --- Enable Drag-to-Move ---
        # We need a Gtk.GestureDrag to make the borderless window movable
        self.drag_handler = Gtk.GestureDrag.new()
        self.drag_handler.connect("drag-begin", self._on_drag_begin)
        self.drag_handler.connect("drag-update", self._on_drag_update)
        self.add_controller(self.drag_handler)

        main_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        main_box.set_margin_top(12)
        main_box.set_margin_bottom(12)
        main_box.set_margin_start(12)
        main_box.set_margin_end(12)
        # self.set_child(main_box) # <-- Removed, will be set by overlay

        # Create and add the controls
        self.controls = PlaybackControls()
        main_box.append(self.controls)
        
        # --- Create a "Close" button for the mini-player ---
        close_button = Gtk.Button.new_from_icon_name("window-close-symbolic")
        close_button.set_valign(Gtk.Align.START)
        close_button.set_halign(Gtk.Align.END)
        close_button.add_css_class("flat")
        
        # We connect "clicked" to the window's "close-request" action
        close_button.connect("clicked", lambda x: self.close())
        
        # To put the button in the corner, we use an Overlay
        overlay = Gtk.Overlay()
        overlay.set_child(main_box)
        overlay.add_overlay(close_button)
        
        self.set_child(overlay)
        
        # We also need to get the app and connect signals
        # This will be done in application.py after creation.

    def _on_drag_begin(self, gesture, x, y):
        # Start a "move" operation when the user clicks and drags
        surface = self.get_native().get_surface()
        gesture.set_state(Gtk.EventSequenceState.CLAIMED)
        
        # Set cursor to "grabbing"
        cursor = Gdk.Cursor.new_from_name("grabbing")
        if cursor:
            gesture.get_device().set_cursor(cursor)
        
        surface.begin_move(gesture.get_device(), gesture.get_current_event().get_button())

    def _on_drag_update(self, gesture, x, y):
        # This function is required, but the move is handled by the system
        pass