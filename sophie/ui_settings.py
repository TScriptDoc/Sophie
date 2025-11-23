# sophie/ui_settings.py

import gi
gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')
from gi.repository import Gtk, Adw, Gio, GLib # type: ignore
import subprocess

# We import the settings object from our new config module
from . import config 

class SophieSettingsWindow(Adw.PreferencesWindow):
    """
    The main preferences window for the application.
    It uses GSettings for data binding.
    """
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.set_modal(True)
        self.set_search_enabled(False)
        self.set_title("Preferences")

        # --- Page 1: General Settings ---
        page1 = Adw.PreferencesPage.new()
        page1.set_title("General")
        page1.set_icon_name("preferences-system-symbolic")
        self.add(page1)

        # --- Group for Piper paths ---
        path_group = Adw.PreferencesGroup.new()
        path_group.set_title("Piper Configuration")
        path_group.set_description("Paths to your Piper TTS installation")
        page1.add(path_group)

        # Piper Executable Row
        self.piper_exe_row = Adw.EntryRow.new()
        self.piper_exe_row.set_title("Piper Executable Path")
        path_group.add(self.piper_exe_row)

        # Piper Model Row
        self.model_path_row = Adw.EntryRow.new()
        self.model_path_row.set_title("Default Model Path (.onnx)")
        path_group.add(self.model_path_row)
        
        # Bind the rows directly to our GSettings keys
        config.settings.bind(
            "piper-executable", 
            self.piper_exe_row, 
            "text", 
            Gio.SettingsBindFlags.DEFAULT
        )
        
        config.settings.bind(
            "model-path", 
            self.model_path_row, 
            "text", 
            Gio.SettingsBindFlags.DEFAULT
        )

        # --- Group for Application Behavior ---
        behavior_group = Adw.PreferencesGroup.new()
        behavior_group.set_title("Application Behavior")
        page1.add(behavior_group)

        # "Start Reading on Launch" Switch
        self.start_reading_row = Adw.SwitchRow.new()
        self.start_reading_row.set_title("Start Reading on Launch")
        self.start_reading_row.set_subtitle("Automatically read selected text when Sophie starts")
        behavior_group.add(self.start_reading_row)
        
        config.settings.bind(
            "start-reading-on-launch",
            self.start_reading_row,
            "active",
            Gio.SettingsBindFlags.DEFAULT
        )

        # "Configure Hotkey" Action Row
        self.hotkey_row = Adw.ActionRow.new()
        self.hotkey_row.set_title("Configure Hotkey")
        self.hotkey_row.set_subtitle("Opens GNOME Settings to create a custom shortcut")
        self.hotkey_row.set_icon_name("preferences-desktop-keyboard-shortcuts-symbolic")
        self.hotkey_row.set_activatable(True)
        self.hotkey_row.connect("activated", self.on_open_keyboard_settings)
        behavior_group.add(self.hotkey_row)


        # --- Page 2: Voice Characteristics ---
        page2 = Adw.PreferencesPage.new()
        page2.set_title("Voice")
        page2.set_icon_name("audio-speakers-symbolic")
        self.add(page2)

        voice_group = Adw.PreferencesGroup.new()
        voice_group.set_title("Voice Characteristics")
        voice_group.set_description("Adjust the sound of the generated voice")
        page2.add(voice_group)

        # Length Scale (Speed)
        adj_length = Gtk.Adjustment.new(
            config.settings.get_double('voice-length-scale'), # default
            0.1,  # min
            2.0,  # max
            0.1,  # step
            0.5,  # page
            0
        )
        self.length_row = Adw.SpinRow(adjustment=adj_length, digits=1)
        self.length_row.set_title("Voice Speed (Length Scale)")
        self.length_row.set_subtitle("Lower is faster (Default: 1.0)")
        voice_group.add(self.length_row)
        
        config.settings.bind(
            "voice-length-scale",
            self.length_row.get_adjustment(),
            "value",
            Gio.SettingsBindFlags.DEFAULT
        )

        # Noise Scale (Expressiveness)
        adj_noise_s = Gtk.Adjustment.new(
            config.settings.get_double('voice-noise-scale'), # default
            0.0,  # min
            1.0,  # max
            0.1,  # step
            0.2,  # page
            0
        )
        self.noise_s_row = Adw.SpinRow(adjustment=adj_noise_s, digits=2)
        self.noise_s_row.set_title("Expressiveness (Noise Scale)")
        self.noise_s_row.set_subtitle("Default: 0.667")
        voice_group.add(self.noise_s_row)
        
        config.settings.bind(
            "voice-noise-scale",
            self.noise_s_row.get_adjustment(),
            "value",
            Gio.SettingsBindFlags.DEFAULT
        )
        
        # Noise W (Phoneme Variation)
        adj_noise_w = Gtk.Adjustment.new(
            config.settings.get_double('voice-noise-w'), # default
            0.0,  # min
            1.0,  # max
            0.1,  # step
            0.2,  # page
            0
        )
        self.noise_w_row = Adw.SpinRow(adjustment=adj_noise_w, digits=2)
        self.noise_w_row.set_title("Phoneme Variation (Noise W)")
        self.noise_w_row.set_subtitle("Default: 0.8")
        voice_group.add(self.noise_w_row)
        
        config.settings.bind(
            "voice-noise-w",
            self.noise_w_row.get_adjustment(),
            "value",
            Gio.SettingsBindFlags.DEFAULT
        )

        # Speaker ID
        adj_speaker = Gtk.Adjustment.new(
            config.settings.get_int('voice-speaker-id'), # default
            0,    # min
            100,  # max
            1,    # step
            5,    # page
            0
        )
        self.speaker_row = Adw.SpinRow(adjustment=adj_speaker, digits=0)
        self.speaker_row.set_title("Speaker ID")
        self.speaker_row.set_subtitle("For multi-speaker models (Default: 0)")
        voice_group.add(self.speaker_row)
        
        config.settings.bind(
            "voice-speaker-id",
            self.speaker_row.get_adjustment(),
            "value",
            Gio.SettingsBindFlags.DEFAULT
        )

        # --- Page 3: Downloadable Models (FIX: Re-added) ---
        page3 = Adw.PreferencesPage.new()
        page3.set_title("Models")
        page3.set_icon_name("folder-download-symbolic")
        self.add(page3)
        
        models_group = Adw.PreferencesGroup.new()
        models_group.set_title("Manage Models")
        page3.add(models_group)
        
        # This is a placeholder to build on later
        info_row = Adw.ActionRow.new()
        info_row.set_title("Download New Models")
        info_row.set_subtitle("This feature is coming soon!")
        info_row.set_activatable(False)
        models_group.add(info_row)


    def on_open_keyboard_settings(self, row):
        """
        Tries to open the GNOME Control Center to the keyboard shortcuts page.
        """
        try:
            # --- FIX for Bug 2 ---
            # Use 'keyboard' which is more stable and correct
            subprocess.Popen(["gnome-control-center", "keyboard"])
        except Exception as e:
            print(f"Failed to open keyboard settings: {e}", file=sys.stderr)
            # Fallback dialog
            dialog = Adw.MessageDialog(
                transient_for=self,
                heading="Could Not Open Settings",
                body="Could not automatically open the keyboard settings.\n\nPlease open 'Settings -> Keyboard -> Keyboard Shortcuts' manually."
            )
            dialog.add_response("ok", "OK")
            dialog.set_default_response("ok")
            dialog.connect("response", lambda d, r: d.close())
            dialog.present()