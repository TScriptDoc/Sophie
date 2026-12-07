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
from .generation import GenerationService
from .playback import PlaybackService

# --- UPDATED: Define Sandbox Paths per user request ---
# Get the project root (e.g., ~/Projects/Sophie)
APP_PROJECT_ROOT = Path(__file__).parent.parent 

# The piper tarball extracts its own 'piper' folder.
# So we set the *extraction target* to the project root.
PIPER_EXTRACTION_TARGET_DIR = APP_PROJECT_ROOT 

# The models go inside the OS-appropriate user data directory
# (e.g. ~/.local/share/sophie/models on Linux/GNOME,
# ~/Library/Application Support/Sophie/models on macOS,
# %LOCALAPPDATA%/Sophie/models on Windows)
PIPER_MODEL_INSTALL_DIR = utils.get_default_models_dir()

# These are the *resulting* paths that will be saved to GSettings
DEFAULT_PIPER_EXE_PATH = PIPER_EXTRACTION_TARGET_DIR / "piper" / "piper"
DEFAULT_MODEL_ONNX_PATH = PIPER_MODEL_INSTALL_DIR / f"{utils.DEFAULT_VOICE_KEY}.onnx"


class GtkPlayerWindow(Adw.ApplicationWindow):
    def __init__(self, *args, **kwargs):
        app = kwargs.pop('application', None)
        super().__init__(application=app, title="Sophie", **kwargs)

        # --- Backend Services ---
        self.generation_service = GenerationService()
        self.playback_service = PlaybackService(
            on_position_update=self._on_playback_position_update,
            on_duration_update=self._on_playback_duration_update,
            on_playback_finished=self._on_playback_finished
        )
        
        # --- System Dependencies ---
        self.xclip_path = None
        self.mpv_path = None
        self.ffmpeg_path = None

        # --- UI State ---
        self.current_state = "IDLE"
        self.text_to_read = None
        self.audio_file_mp3 = None # Path to the *current* playable mp3
        
        # --- Use Adw.HeaderBar ---
        header_bar = Adw.HeaderBar()
        # Note: We do NOT call set_titlebar() here. It's part of the content layout now.

        self._setup_actions() # Must be before menu creation

        # --- HeaderBar Actions ---
        self.reload_button = Gtk.Button.new_from_icon_name("view-refresh-symbolic")
        self.reload_button.set_tooltip_text("Read new selected text")
        self.reload_button.connect("clicked", self.on_reload_text_and_play)
        header_bar.pack_start(self.reload_button)

        menu_model = Gio.Menu.new()
        menu_model.append("Preferences", "app.preferences")
        menu_model.append("Save MP3 as...", "app.download-audio")
        quit_section_menu = Gio.Menu.new()
        quit_section_menu.append("Quit", "app.quit")
        menu_model.append_section(None, quit_section_menu)
        
        popover_menu = Gtk.PopoverMenu.new_from_model(menu_model)
        menu_button = Gtk.MenuButton.new()
        menu_button.set_icon_name("open-menu-symbolic")
        menu_button.set_tooltip_text("Menu")
        menu_button.set_popover(popover_menu)
        header_bar.pack_end(menu_button)
        
        self.show_text_button = Gtk.ToggleButton.new()
        self.show_text_button.set_icon_name(
            self._pick_icon_name(
                (
                    "view-reveal-symbolic",
                    "dialog-information-symbolic",
                    "document-properties-symbolic",
                    "text-x-generic-symbolic",
                )
            )
        )
        self.show_text_button.set_tooltip_text("Show/Hide Text")
        self.show_text_button.connect("toggled", self.on_show_text_toggled)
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
        root_vbox.set_hexpand(True)
        root_vbox.set_vexpand(True)
        root_vbox.append(header_bar) 
        self.set_content(root_vbox) 

        # --- Main Layout (VBox) ---
        main_vbox = Gtk.Box.new(Gtk.Orientation.VERTICAL, 10)
        main_vbox.set_hexpand(True)
        main_vbox.set_vexpand(True)
        main_vbox.set_margin_top(10)
        main_vbox.set_margin_bottom(10)
        main_vbox.set_margin_start(10)
        main_vbox.set_margin_end(10)
        root_vbox.append(main_vbox)

        self.status_label = Gtk.Label(label="Initializing...")
        self.status_label.set_halign(Gtk.Align.FILL)
        self.status_label.set_hexpand(True)
        # Use Pango for proper text shortening if it gets too long
        self.status_label.set_ellipsize(Pango.EllipsizeMode.END)
        main_vbox.append(self.status_label)

        # --- Text Revealer ---
        self.text_buffer = Gtk.TextBuffer.new()
        self.text_view = Gtk.TextView.new_with_buffer(self.text_buffer)
        self.text_view.set_editable(False)
        self.text_view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        self.text_view.set_left_margin(5); self.text_view.set_right_margin(5)
        self.text_view.set_top_margin(5); self.text_view.set_bottom_margin(5)
        self.text_view.set_hexpand(True)
        self.text_view.set_vexpand(True)
        self.scrolled_window = Gtk.ScrolledWindow.new()
        self.scrolled_window.set_child(self.text_view)
        self.scrolled_window.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.scrolled_window.set_min_content_height(120)
        self.scrolled_window.set_propagate_natural_height(False)
        self.scrolled_window.set_hexpand(True)
        self.scrolled_window.set_vexpand(True)
        self.scrolled_window.set_halign(Gtk.Align.FILL)
        self.scrolled_window.set_valign(Gtk.Align.FILL)
        self.text_revealer = Gtk.Revealer.new()
        self.text_revealer.set_child(self.scrolled_window)
        self.text_revealer.set_transition_type(Gtk.RevealerTransitionType.SLIDE_DOWN)
        self.text_revealer.set_hexpand(True)
        self.text_revealer.set_vexpand(False)
        self.text_revealer.set_halign(Gtk.Align.FILL)
        self.text_revealer.set_valign(Gtk.Align.FILL)
        self.text_revealer.set_reveal_child(False)
        main_vbox.append(self.text_revealer)
        # -----------------------------------

        # --- Gtk.Stack for UI states ---
        self.stack = Gtk.Stack.new()
        self.stack.set_transition_type(Gtk.StackTransitionType.SLIDE_LEFT_RIGHT)
        self.stack.set_hexpand(True)
        self.stack.set_vexpand(True)
        self.stack.set_valign(Gtk.Align.END)
        main_vbox.append(self.stack)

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
        
        # New: Progress bar for downloads
        self.download_progress_bar = Gtk.ProgressBar.new()
        self.download_progress_bar.set_visible(False) # Hidden by default
        self.download_progress_bar.set_size_request(200, -1)
        generating_box.append(self.download_progress_bar)

        self.cancel_button = Gtk.Button.new_with_label("Cancel")
        self.cancel_button.set_icon_name("process-stop-symbolic")
        self.cancel_button.set_tooltip_text("Cancel Operation")
        self.cancel_button.add_css_class("destructive-action")
        self.cancel_button.connect("clicked", self.on_cancel_generation)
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
        self.slider_value_changed_handler = self.playback_slider.connect("value-changed", self.on_slider_value_changed)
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
        self.speed_dropdown.connect("notify::selected-item", self.on_speed_changed)
        self.speed_dropdown.set_tooltip_text("Playback Speed")
        playback_controls_box.append(self.speed_dropdown)
        self.seek_backward_button = Gtk.Button.new_from_icon_name("media-seek-backward-symbolic")
        self.seek_backward_button.connect("clicked", self.on_seek_backward)
        self.seek_backward_button.set_tooltip_text(f"Seek {self.seek_amount}s Backward")
        playback_controls_box.append(self.seek_backward_button)
        self.play_pause_button = Gtk.Button()
        self.play_pause_button.set_icon_name("media-playback-start-symbolic")
        self.play_pause_button.connect("clicked", self.on_toggle_play_pause)
        self.play_pause_button.set_tooltip_text("Play/Pause")
        playback_controls_box.append(self.play_pause_button)
        self.seek_forward_button = Gtk.Button.new_from_icon_name("media-seek-forward-symbolic")
        self.seek_forward_button.connect("clicked", self.on_seek_forward)
        self.seek_forward_button.set_tooltip_text(f"Seek {self.seek_amount}s Forward")
        playback_controls_box.append(self.seek_forward_button)
        playback_page_vbox.append(playback_controls_box)
        self.stack.add_named(playback_page_vbox, "playback")

        # --- Final Setup ---
        self.set_ui_state("IDLE")
        if self.gsettings:
            self.apply_color_scheme()
            try:
                self.gsettings.connect("changed::color-scheme", self.on_color_scheme_changed)
            except Exception:
                pass
        self.connect("close-request", self.on_close)
        
    # --- Icon & Theme helpers ---
    def _pick_icon_name(self, candidates, default="dialog-information-symbolic"):
        display = self.get_display()
        if display is not None:
            theme = Gtk.IconTheme.get_for_display(display)
            for name in candidates:
                if theme.has_icon(name):
                    return name
        return default

    def on_color_scheme_changed(self, settings, key):
        self.apply_color_scheme()

    def apply_color_scheme(self):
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

    def set_ui_state(self, state):
        self.current_state = state
        has_text = bool(self.text_to_read)
        has_audio = bool(self.audio_file_mp3)
        app = self.get_application()
        download_action = app.lookup_action("download-audio")
        
        # Hide download progress by default
        self.download_progress_bar.set_visible(False)
        self.spinner.set_visible(True)

        if state == "IDLE":
            self.stack.set_visible_child_name("idle")
            self.reload_button.set_sensitive(True)
            self.show_text_button.set_sensitive(has_text)
            if download_action: download_action.set_enabled(has_audio)
            
        elif state == "INSTALLING" or state == "DOWNLOADING":
            self.stack.set_visible_child_name("generating")
            self.spinner.start()
            # If specifically downloading, show progress bar
            if state == "DOWNLOADING":
                self.spinner.set_visible(False)
                self.download_progress_bar.set_visible(True)
            self.cancel_button.set_sensitive(False) # Can't easily cancel system installs
            self.reload_button.set_sensitive(False)
            self.show_text_button.set_sensitive(False)
            if download_action: download_action.set_enabled(False)

        elif state == "GENERATING":
            self.stack.set_visible_child_name("generating")
            self.spinner.start()
            self.cancel_button.set_sensitive(True)
            self.reload_button.set_sensitive(False)
            self.show_text_button.set_sensitive(has_text)
            if download_action: download_action.set_enabled(False)
        
        elif state == "READY" or state == "PLAYING" or state == "PAUSED":
            self.spinner.stop()
            self.stack.set_visible_child_name("playback")
            is_playing = (state == "PLAYING")
            self.play_pause_button.set_icon_name("media-playback-pause-symbolic" if is_playing else "media-playback-start-symbolic")
            self.play_pause_button.set_sensitive(True)
            self.seek_backward_button.set_sensitive(True)
            self.seek_forward_button.set_sensitive(True)
            self.playback_slider.set_sensitive(True)
            self.reload_button.set_sensitive(True)
            self.show_text_button.set_sensitive(True)
            if download_action: download_action.set_enabled(True)
        
        elif state == "FATAL_ERROR":
            self.stack.set_visible_child_name("idle")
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

    # --- Dependency Checking & Piper/Model Download (HEAVILY REVISED) ---
    
    def check_dependencies(self):
        """
        Checks all dependencies in a specific order.
        If a check fails, it shows a dialog and STOPS.
        The dialog's success callback will re-start this check.
        """
        self.show_message("Checking configuration...")
        self.set_ui_state("IDLE")
        self.reload_button.set_sensitive(False)
        
        if not config.settings:
            self.show_fatal_error("Configuration Error", "GSettings schema could not be loaded.")
            return

        # 1. Check System Tools
        self.show_message("Checking system dependencies (xclip, mpv, ffmpeg)...")
        for tool, package in [("xclip", "xclip"), ("mpv", "mpv"), ("ffmpeg", "ffmpeg")]:
            if not shutil.which(tool):
                self.show_install_dependency_dialog(package, f"dnf install {package}")
                return # Stop and wait for install

        # 2. Check Piper
        self.show_message("Checking Piper installation...")
        # Check the *default* sandbox path if GSetting is empty or wrong
        piper_exe = Path(config.settings.get_string('piper-executable'))
        if not piper_exe.exists():
            # If the GSetting path is bad, also check our sandbox default
            if not DEFAULT_PIPER_EXE_PATH.exists():
                self.show_download_piper_dialog() # Stop and wait for download
                return
            else:
                # Sandbox default exists, GSetting is just wrong. Fix it.
                config.settings.set_string('piper-executable', str(DEFAULT_PIPER_EXE_PATH))
                # Continue to next check
        
        # 3. Check Model
        self.show_message("Checking voice model...")
        model_path_str = config.settings.get_string('model-path').strip()
        model_path = Path(model_path_str) if model_path_str else None
        config_path = Path(f"{model_path}.json") if model_path else None

        if not model_path or not model_path.is_file() or not config_path.is_file():
            # Check default model in OS models dir, or any other installed model there
            if DEFAULT_MODEL_ONNX_PATH.is_file() and Path(f"{DEFAULT_MODEL_ONNX_PATH}.json").is_file():
                config.settings.set_string('model-path', str(DEFAULT_MODEL_ONNX_PATH))
            else:
                valid_installed = [
                    m for m in utils.list_installed_models(PIPER_MODEL_INSTALL_DIR)
                    if m["has_config"]
                ]
                if valid_installed:
                    config.settings.set_string('model-path', str(valid_installed[0]["onnx_path"]))
                else:
                    self.show_download_model_dialog() # Stop and wait for download
                    return

        # 4. All checks passed!
        self.show_message("Ready. Fetching selected text...")
        self.set_ui_state("IDLE")
        self.reload_button.set_sensitive(True)
        GLib.idle_add(self.initial_fetch_and_generate)

    def show_download_piper_dialog(self):
        dialog = Adw.MessageDialog(
            transient_for=self,
            heading="Piper TTS Not Found",
            body=f"Sophie needs the 'piper' executable.\n\nWould you like to download and install it to:\n{PIPER_EXTRACTION_TARGET_DIR / 'piper'}"
        )
        dialog.add_response("cancel", "Exit")
        dialog.add_response("download", "Download & Install")
        dialog.set_response_appearance("download", Adw.ResponseAppearance.SUGGESTED)
        dialog.set_default_response("download")
        dialog.set_close_response("cancel")

        def on_response(d, response):
            d.close()
            if response == "download":
                self.start_piper_download()
            else:
                self.get_application().quit()

        dialog.connect("response", on_response)
        dialog.present()

    def start_piper_download(self):
        self.set_ui_state("DOWNLOADING")
        self.show_message("Downloading Piper... (0%)")
        self.download_progress_bar.set_fraction(0.0)

        # Use the new sandbox path
        install_dir = PIPER_EXTRACTION_TARGET_DIR # Extract to project root

        def download_thread():
            try:
                def progress_callback(current, total):
                    fraction = current / total if total > 0 else 0
                    GLib.idle_add(self._update_download_progress, "Piper", fraction)

                exe_path = utils.download_and_extract_piper(install_dir, on_progress=progress_callback)
                GLib.idle_add(self._on_piper_download_success, str(exe_path))
            except Exception as e:
                 GLib.idle_add(self._on_piper_download_error, str(e))

        threading.Thread(target=download_thread, daemon=True).start()

    def _update_download_progress(self, item_name, fraction):
        self.download_progress_bar.set_fraction(fraction)
        if fraction < 1:
            self.show_message(f"Downloading {item_name}... ({int(fraction * 100)}%)")
        else:
            self.show_message(f"Installing {item_name}...")


    def _on_piper_download_success(self, exe_path_str):
        # Update GSettings with the new path
        config.settings.set_string('piper-executable', exe_path_str)
        self.show_message("Piper installed successfully.")
        # Re-run checks, which will now check for the model
        GLib.idle_add(self.check_dependencies)

    def _on_piper_download_error(self, error_msg):
        self.show_error_dialog("Piper Download Failed", f"Could not download Piper:\n{error_msg}")
        self.set_ui_state("IDLE")
        self.reload_button.set_sensitive(False)

    # --- NEW: Model Download Flow ---

    def show_download_model_dialog(self):
        dialog = Adw.MessageDialog(
            transient_for=self,
            heading="Default Model Missing",
            body=f"Piper is installed, but the default voice model is missing.\n\nWould you like to download it now to:\n{PIPER_MODEL_INSTALL_DIR}"
        )
        dialog.add_response("cancel", "Exit")
        dialog.add_response("download", "Download Model")
        dialog.set_response_appearance("download", Adw.ResponseAppearance.SUGGESTED)
        dialog.set_default_response("download")
        dialog.set_close_response("cancel")

        def on_response(d, response):
            d.close()
            if response == "download":
                self.start_model_download()
            else:
                self.get_application().quit()

        dialog.connect("response", on_response)
        dialog.present()

    def start_model_download(self):
        self.set_ui_state("DOWNLOADING")
        self.show_message("Downloading Model... (0%)")
        self.download_progress_bar.set_fraction(0.0)

        # Use the new sandbox path
        install_dir = PIPER_MODEL_INSTALL_DIR

        def download_thread():
            try:
                def progress_callback(filename, current, total):
                    fraction = current / total if total > 0 else 0
                    GLib.idle_add(self._update_download_progress, filename, fraction)

                onnx_path = utils.download_default_model(install_dir, on_progress=progress_callback)
                GLib.idle_add(self._on_model_download_success, str(onnx_path))
            except Exception as e:
                 GLib.idle_add(self._on_model_download_error, str(e))

        threading.Thread(target=download_thread, daemon=True).start()

    def _on_model_download_success(self, onnx_path_str):
        # Update GSettings with the new path
        config.settings.set_string('model-path', onnx_path_str)
        self.show_message("Model installed successfully.")
        # Re-run checks, which will now pass
        GLib.idle_add(self.check_dependencies)

    def _on_model_download_error(self, error_msg):
        self.show_error_dialog("Model Download Failed", f"Could not download model:\n{error_msg}")
        self.set_ui_state("IDLE")
        self.reload_button.set_sensitive(False)

    # --- System Installers (no change) ---
    def initial_fetch_and_generate(self):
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

    def show_install_dependency_dialog(self, package_name, install_cmd_example):
        dialog = Adw.MessageDialog(
            transient_for=self,
            heading=f"Missing Dependency: {package_name}",
            body=f"Sophie needs '{package_name}' to work.\n\nWould you like to try installing it now?\n(You may be asked for your system password)"
        )
        dialog.add_response("cancel", "Exit")
        dialog.add_response("install", "Install")
        dialog.set_response_appearance("install", Adw.ResponseAppearance.SUGGESTED)
        dialog.set_default_response("install")
        dialog.set_close_response("cancel")
        dialog.connect("response", lambda d, r: (d.close(), self._run_install_command(package_name, package_name) if r == "install" else self.get_application().quit()))
        dialog.present()

    def _install_complete_callback(self, success, dependency_name, package_name):
        if success:
            self.show_message(f"Installed {dependency_name}. Re-checking...")
            GLib.idle_add(self.check_dependencies)
        else:
            self.show_error_dialog("Installation Failed", f"Could not install '{package_name}'.\nPlease install it manually.")
            self.set_ui_state("IDLE")
            self.reload_button.set_sensitive(False)
        return False

    def _run_install_command(self, dependency_name, package_name):
        self.show_message(f"Installing {dependency_name}...")
        self.set_ui_state("INSTALLING")
        def install_thread():
            try:
                pkg_mgr = "dnf" if shutil.which("dnf") else "apt" if shutil.which("apt") else None
                if not pkg_mgr: raise RuntimeError("No known package manager found.")
                res = subprocess.run(["pkexec", pkg_mgr, "install", "-y", package_name], capture_output=False, check=False)
                GLib.idle_add(self._install_complete_callback, res.returncode == 0, dependency_name, package_name)
            except Exception:
                GLib.idle_add(self._install_complete_callback, False, dependency_name, package_name)
        threading.Thread(target=install_thread, daemon=True).start()

    # --- UI Action Handlers ---
    def on_show_text_toggled(self, button):
        show = button.get_active()
        self.text_revealer.set_vexpand(show)
        self.stack.set_vexpand(not show)
        self.text_revealer.set_reveal_child(show)

    def on_reload_text_and_play(self, widget):
        self.playback_service.stop(silent=True)
        self.generation_service.cancel(wait=True)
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
        self.set_ui_state("GENERATING")
        self.show_message("Generating audio...")
        self.generation_service.generate(cleaned_text, self.show_message, self._on_generation_complete, self._on_generation_error, self._on_generation_cancel)

    def on_cancel_generation(self, widget=None):
        self.show_message("Cancelling...")
        self.generation_service.cancel()
        self.cancel_button.set_sensitive(False)

    def on_toggle_play_pause(self, widget):
        if not self.playback_service.player_process:
            if self.audio_file_mp3:
                try:
                    speed = self.speed_dropdown.get_selected_item().get_string().replace("x", "")
                    self.playback_service.play(self.audio_file_mp3, speed)
                    self.set_ui_state("PLAYING")
                    self.show_message("Playing...")
                except Exception as e:
                    self.show_error_dialog("Playback Error", f"Could not start MPV: {e}")
            return
        is_paused = self.playback_service.toggle_play_pause()
        self.set_ui_state("PAUSED" if is_paused else "PLAYING")
        self.show_message("Paused." if is_paused else "Playing...")

    def on_seek_backward(self, button): self.playback_service.seek(-self.seek_amount, relative=True)
    def on_seek_forward(self, button): self.playback_service.seek(self.seek_amount, relative=True)
    def on_speed_changed(self, d, p):
        item = d.get_selected_item()
        if item: self.playback_service.set_speed(item.get_string().replace("x", ""))
    def on_slider_value_changed(self, slider):
        self.playback_service.seek(slider.get_value(), relative=False)
        self.time_pos_label.set_text(utils.format_time(slider.get_value()))

    # --- Service Callbacks ---
    def _on_generation_complete(self, mp3_path):
        self.audio_file_mp3 = Path(mp3_path)
        self.show_message("Playing...")
        try:
            speed = self.speed_dropdown.get_selected_item().get_string().replace("x", "")
            self.playback_service.play(self.audio_file_mp3, speed)
            self.set_ui_state("PLAYING")
        except Exception as e:
            self.show_error_dialog("Playback Error", f"Could not start MPV: {e}")

    def _on_generation_error(self, error_message):
        self.set_ui_state("IDLE")
        self.show_message("Ready (Previous attempt failed)")
        print(error_message, file=sys.stderr)

        # REVISED: Dialog now offers to "Check Setup"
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
                # Re-run the entire dependency check flow.
                # This will find the broken/missing piper/model
                # and offer to re-download.
                self.check_dependencies()

        dialog.connect("response", on_response)
        dialog.present()

    def _on_generation_cancel(self):
        self.show_message("Ready.")
        self.set_ui_state("IDLE")
        self.audio_file_mp3 = None

    def _on_playback_position_update(self, pos):
        self.playback_slider.handler_block(self.slider_value_changed_handler)
        self.playback_slider.set_value(pos)
        self.playback_slider.handler_unblock(self.slider_value_changed_handler)
        self.time_pos_label.set_text(utils.format_time(pos))
    def _on_playback_duration_update(self, dur):
        self.playback_slider.set_range(0, dur)
        self.time_dur_label.set_text(utils.format_time(dur))
    def _on_playback_finished(self):
        self.show_message("Finished.")
        self.set_ui_state("READY")
        self.playback_slider.handler_block(self.slider_value_changed_handler)
        self.playback_slider.set_value(0)
        self.playback_slider.handler_unblock(self.slider_value_changed_handler)
        self.time_pos_label.set_text("00:00")

    # --- Menu & Close ---
    def _setup_actions(self):
        app = self.get_application()
        if not app: return
        act_dl = Gio.SimpleAction.new("download-audio", None)
        act_dl.connect("activate", self.on_download_audio)
        act_dl.set_enabled(False)
        app.add_action(act_dl)
        act_q = Gio.SimpleAction.new("quit", None)
        act_q.connect("activate", lambda a, p: app.quit())
        app.add_action(act_q)

    def on_download_audio(self, action, param):
        if self.audio_file_mp3 and self.audio_file_mp3.exists():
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