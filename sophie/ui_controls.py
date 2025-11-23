# sophie/ui_controls.py
# This widget contains the playback controls stack (Idle, Generating, Playback)
# It is a self-contained "View" that the main window will control.

import gi  # type: ignore
gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')
from gi.repository import Gtk, Adw, Pango # type: ignore

# Local project imports
from . import config

class PlaybackControls(Gtk.Box):
    """
    A Gtk.Box that contains the Gtk.Stack for all playback UI
    (Idle, Generating, and Playback controls).
    """
    def __init__(self, **kwargs):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, **kwargs)
        
        # --- Gtk.Stack for UI states ---
        self.stack = Gtk.Stack.new()
        self.stack.set_transition_type(Gtk.StackTransitionType.SLIDE_LEFT_RIGHT)
        self.stack.set_vexpand(True)
        self.stack.set_valign(Gtk.Align.END)
        self.append(self.stack)

        # --- Stack Page 1: "Idle" ---
        idle_box = Gtk.Box.new(Gtk.Orientation.VERTICAL, 10)
        idle_box.set_valign(Gtk.Align.CENTER); idle_box.set_halign(Gtk.Align.CENTER)
        idle_box.set_size_request(-1, 90)
        idle_label = Gtk.Label(label="Select text and press Reload")
        idle_label.add_css_class("dim-label")
        idle_box.append(idle_label)
        self.stack.add_named(idle_box, "idle")

        # --- Stack Page 2: "Generating" / "Downloading" ---
        generating_box = Gtk.Box.new(Gtk.Orientation.VERTICAL, 10)
        generating_box.set_valign(Gtk.Align.CENTER); generating_box.set_halign(Gtk.Align.CENTER)
        generating_box.set_size_request(-1, 90)
        self.spinner = Gtk.Spinner.new()
        generating_box.append(self.spinner)
        
        self.download_progress_bar = Gtk.ProgressBar.new()
        self.download_progress_bar.set_visible(False)
        self.download_progress_bar.set_size_request(200, -1)
        generating_box.append(self.download_progress_bar)

        self.cancel_button = Gtk.Button.new_with_label("Cancel")
        self.cancel_button.set_icon_name("process-stop-symbolic")
        self.cancel_button.set_tooltip_text("Cancel Operation")
        self.cancel_button.add_css_class("destructive-action")
        generating_box.append(self.cancel_button)
        self.stack.add_named(generating_box, "generating")

        # --- Stack Page 3: "Playback" ---
        playback_page_vbox = Gtk.Box.new(Gtk.Orientation.VERTICAL, 6)
        playback_page_vbox.set_valign(Gtk.Align.CENTER)
        
        # -- Progress Bar --
        progress_box = Gtk.Box.new(Gtk.Orientation.HORIZONTAL, 6)
        self.time_pos_label = Gtk.Label(label="00:00")
        progress_box.append(self.time_pos_label)
        self.playback_slider = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, 100, 1)
        self.playback_slider.set_hexpand(True)
        self.playback_slider.set_draw_value(False)
        progress_box.append(self.playback_slider)
        self.time_dur_label = Gtk.Label(label="00:00")
        progress_box.append(self.time_dur_label)
        playback_page_vbox.append(progress_box)

        # -- Playback Controls --
        self.seek_amount = config.settings.get_double('seek-amount')
        
        playback_controls_box = Gtk.Box.new(Gtk.Orientation.HORIZONTAL, 6)
        playback_controls_box.set_halign(Gtk.Align.CENTER)
        playback_controls_box.set_valign(Gtk.Align.CENTER)
        playback_controls_box.set_margin_top(6)
        speed_options = ["0.75x", "1.0x", "1.25x", "1.5x", "1.75x", "2.0x"]
        self.speed_dropdown = Gtk.DropDown.new_from_strings(speed_options)
        self.speed_dropdown.set_selected(1)
        self.speed_dropdown.set_tooltip_text("Playback Speed")
        playback_controls_box.append(self.speed_dropdown)
        
        self.seek_backward_button = Gtk.Button.new_from_icon_name("media-seek-backward-symbolic")
        self.seek_backward_button.set_tooltip_text(f"Seek {self.seek_amount}s Backward")
        playback_controls_box.append(self.seek_backward_button)
        
        self.play_pause_button = Gtk.Button()
        self.play_pause_button.set_icon_name("media-playback-start-symbolic")
        self.play_pause_button.set_tooltip_text("Play/Pause")
        playback_controls_box.append(self.play_pause_button)
        
        self.seek_forward_button = Gtk.Button.new_from_icon_name("media-seek-forward-symbolic")
        self.seek_forward_button.set_tooltip_text(f"Seek {self.seek_amount}s Forward")
        playback_controls_box.append(self.seek_forward_button)
        
        playback_page_vbox.append(playback_controls_box)
        self.stack.add_named(playback_page_vbox, "playback")

    def set_ui_state(self, state, has_text=False, has_audio=False):
        """
        Controls the visibility of widgets based on application state.
        This logic is now self-contained in the controls widget.
        """
        # Hide download progress by default
        self.download_progress_bar.set_visible(False)
        self.spinner.set_visible(True)

        if state == "IDLE":
            self.stack.set_visible_child_name("idle")
            
        elif state == "INSTALLING" or state == "DOWNLOADING":
            self.stack.set_visible_child_name("generating")
            self.spinner.start()
            if state == "DOWNLOADING":
                self.spinner.set_visible(False)
                self.download_progress_bar.set_visible(True)
            self.cancel_button.set_sensitive(False)

        elif state == "GENERATING":
            self.stack.set_visible_child_name("generating")
            self.spinner.start()
            self.cancel_button.set_sensitive(True)
        
        elif state == "READY" or state == "PLAYING" or state == "PAUSED":
            self.spinner.stop()
            self.stack.set_visible_child_name("playback")
            is_playing = (state == "PLAYING")
            self.play_pause_button.set_icon_name("media-playback-pause-symbolic" if is_playing else "media-playback-start-symbolic")
            self.play_pause_button.set_sensitive(True)
            self.seek_backward_button.set_sensitive(True)
            self.seek_forward_button.set_sensitive(True)
            self.playback_slider.set_sensitive(True)
        
        elif state == "FATAL_ERROR":
            self.stack.set_visible_child_name("idle")