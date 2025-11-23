# sophie/setup_manager.py
# NEW FILE
# This module handles all application setup, dependency checks,
# and downloading of Piper/models.

import os
import sys
import shutil
import tempfile
import threading
from pathlib import Path

import gi  # type: ignore
gi.require_version('Gtk', '4.0')
gi.require_version('Gio', '2.0')
gi.require_version('Adw', '1')
from gi.repository import Gtk, GLib, Gio, Adw # type: ignore

# Local project imports
from . import config
from . import utils
from .exceptions import MissingDependencyError

# --- Define Sandbox Paths ---
APP_PROJECT_ROOT = Path(__file__).parent.parent 
PIPER_EXTRACTION_TARGET_DIR = APP_PROJECT_ROOT 
PIPER_MODEL_INSTALL_DIR = APP_PROJECT_ROOT / "piper" / "models"
DEFAULT_PIPER_EXE_PATH = PIPER_EXTRACTION_TARGET_DIR / "piper" / "piper"
DEFAULT_MODEL_ONNX_PATH = PIPER_MODEL_INSTALL_DIR / "en_GB-alba-medium.onnx"


class SetupManager:
    def __init__(self, main_window):
        """
        Initializes the setup manager.
        :param main_window: A reference to the main GtkPlayerWindow
        """
        self.win = main_window
        # Get the app from the window
        self.app = main_window.get_application()

    # --- Public Method ---

    def check_dependencies(self):
        """
        Checks all dependencies in a specific order.
        If a check fails, it shows a dialog and STOPS.
        The dialog's success callback will re-start this check.
        """
        self.win.show_message("Checking configuration...")
        self.app.set_ui_state("IDLE") # <-- Use app method
        self.win.reload_button.set_sensitive(False)
        
        if not config.settings:
            self.win.show_fatal_error("Configuration Error", "GSettings schema could not be loaded.")
            return

        # 1. Check System Tools
        self.win.show_message("Checking system dependencies (xclip, mpv, ffmpeg)...")
        for tool, package in [("xclip", "xclip"), ("mpv", "mpv"), ("ffmpeg", "ffmpeg")]:
            if not shutil.which(tool):
                self._show_install_dependency_dialog(package, f"dnf install {package}")
                return # Stop and wait for install

        # 2. Check Piper
        self.win.show_message("Checking Piper installation...")
        piper_exe = Path(config.settings.get_string('piper-executable'))
        if not piper_exe.exists():
            if not DEFAULT_PIPER_EXE_PATH.exists():
                self._show_download_piper_dialog() # Stop and wait for download
                return
            else:
                config.settings.set_string('piper-executable', str(DEFAULT_PIPER_EXE_PATH))
                # Continue
        
        # 3. Check Model
        self.win.show_message("Checking voice model...")
        model_path = Path(config.settings.get_string('model-path'))
        config_path = model_path.with_suffix(model_path.suffix + ".json")
        
        if not model_path.exists() or not config_path.exists():
            if not DEFAULT_MODEL_ONNX_PATH.exists() or not DEFAULT_MODEL_ONNX_PATH.with_suffix(".onnx.json").exists():
                self._show_download_model_dialog() # Stop and wait for download
                return
            else:
                config.settings.set_string('model-path', str(DEFAULT_MODEL_ONNX_PATH))
                # Continue

        # 4. All checks passed!
        self.win.show_message("Ready. Fetching selected text...")
        self.app.set_ui_state("IDLE") # <-- Use app method
        self.win.reload_button.set_sensitive(True)

        if config.settings.get_boolean("start-reading-on-launch"):
            GLib.idle_add(self.win.initial_fetch_and_generate)
        else:
            self.win.show_message("Ready. Select text and press Reload.")
            self.app.set_ui_state("IDLE") # <-- Use app method

    # --- Internal Dialogs ---

    def _show_download_piper_dialog(self):
        dialog = Adw.MessageDialog(
            transient_for=self.win,
            heading="Piper TTS Not Found",
            body=f"Sophie needs the 'piper' executable.\n\nWould you like to download and install it to:\n{PIPER_EXTRACTION_TARGET_DIR / 'piper'}"
        )
        dialog.add_response("cancel", "Exit")
        dialog.add_response("download", "Download & Install")
        dialog.set_response_appearance("download", Adw.ResponseAppearance.SUGGESTED)
        dialog.set_default_response("download")
        dialog.set_close_response("cancel")
        dialog.connect("response", self._on_download_piper_response)
        dialog.present()

    def _show_download_model_dialog(self):
        dialog = Adw.MessageDialog(
            transient_for=self.win,
            heading="Default Model Missing",
            body=f"Piper is installed, but the default voice model is missing.\n\nWould you like to download it now to:\n{PIPER_MODEL_INSTALL_DIR}"
        )
        dialog.add_response("cancel", "Exit")
        dialog.add_response("download", "Download Model")
        dialog.set_response_appearance("download", Adw.ResponseAppearance.SUGGESTED)
        dialog.set_default_response("download")
        dialog.set_close_response("cancel")
        dialog.connect("response", self._on_download_model_response)
        dialog.present()

    def _show_install_dependency_dialog(self, package_name, install_cmd_example):
        dialog = Adw.MessageDialog(
            transient_for=self.win,
            heading=f"Missing Dependency: {package_name}",
            body=f"Sophie needs '{package_name}' to work.\n\nWould you like to try installing it now?\n(You may be asked for your system password)"
        )
        dialog.add_response("cancel", "Exit")
        dialog.add_response("install", "Install")
        dialog.set_response_appearance("install", Adw.ResponseAppearance.SUGGESTED)
        dialog.set_default_response("install")
        dialog.set_close_response("cancel")
        
        def on_response(d, response):
            d.close()
            if response == "install":
                self._run_install_command(package_name, package_name)
            else:
                self.app.quit() # <-- Use app
        
        dialog.connect("response", on_response)
        dialog.present()

    # --- Internal Callbacks & Threads ---

    def _on_download_piper_response(self, d, response):
        d.close()
        if response == "download":
            self._start_piper_download()
        else:
            self.app.quit() # <-- Use app

    def _on_download_model_response(self, d, response):
        d.close()
        if response == "download":
            self._start_model_download()
        else:
            self.app.quit() # <-- Use app

    def _start_piper_download(self):
        self.app.set_ui_state("DOWNLOADING") # <-- Use app
        self.win.show_message("Downloading Piper... (0%)")
        self.win.controls.download_progress_bar.set_fraction(0.0)
        
        def download_thread():
            try:
                def progress_callback(current, total):
                    fraction = current / total if total > 0 else 0
                    GLib.idle_add(self._update_download_progress, "Piper", fraction)

                exe_path = utils.download_and_extract_piper(PIPER_EXTRACTION_TARGET_DIR, on_progress=progress_callback)
                GLib.idle_add(self._on_piper_download_success, str(exe_path))
            except Exception as e:
                 GLib.idle_add(self._on_piper_download_error, str(e))

        threading.Thread(target=download_thread, daemon=True).start()

    def _start_model_download(self):
        self.app.set_ui_state("DOWNLOADING") # <-- Use app
        self.win.show_message("Downloading Model... (0%)")
        self.win.controls.download_progress_bar.set_fraction(0.0)

        def download_thread():
            try:
                def progress_callback(filename, current, total):
                    fraction = current / total if total > 0 else 0
                    GLib.idle_add(self._update_download_progress, filename, fraction)

                onnx_path = utils.download_default_model(PIPER_MODEL_INSTALL_DIR, on_progress=progress_callback)
                GLib.idle_add(self._on_model_download_success, str(onnx_path))
            except Exception as e:
                 GLib.idle_add(self._on_model_download_error, str(e))

        threading.Thread(target=download_thread, daemon=True).start()

    def _update_download_progress(self, item_name, fraction):
        # This is tricky - we need to update *both* windows if they exist
        if self.win:
            self.win.controls.download_progress_bar.set_fraction(fraction)
            self.win.show_message(f"Downloading {item_name}... ({int(fraction * 100)}%)")
        if self.app.mini_player_win:
            self.app.mini_player_win.controls.download_progress_bar.set_fraction(fraction)


    def _on_piper_download_success(self, exe_path_str):
        config.settings.set_string('piper-executable', exe_path_str)
        self.win.show_message("Piper installed successfully.")
        GLib.idle_add(self.check_dependencies) # Re-run checks

    def _on_piper_download_error(self, error_msg):
        self.win.show_error_dialog("Piper Download Failed", f"Could not download Piper:\n{error_msg}")
        self.app.set_ui_state("IDLE") # <-- Use app
        self.win.reload_button.set_sensitive(False)

    def _on_model_download_success(self, onnx_path_str):
        config.settings.set_string('model-path', onnx_path_str)
        self.win.show_message("Model installed successfully.")
        GLib.idle_add(self.check_dependencies) # Re-run checks

    def _on_model_download_error(self, error_msg):
        self.win.show_error_dialog("Model Download Failed", f"Could not download model:\n{error_msg}")
        self.app.set_ui_state("IDLE") # <-- Use app
        self.win.reload_button.set_sensitive(False)

    def _install_complete_callback(self, success, dependency_name, package_name):
        if success:
            self.win.show_message(f"Installed {dependency_name}. Re-checking...")
            GLib.idle_add(self.check_dependencies)
        else:
            self.win.show_error_dialog("Installation Failed", f"Could not install '{package_name}'.\nPlease install it manually.")
            self.app.set_ui_state("IDLE") # <-- Use app
            self.win.reload_button.set_sensitive(False)
        return False

    def _run_install_command(self, dependency_name, package_name):
        self.win.show_message(f"Installing {dependency_name}...")
        self.app.set_ui_state("INSTALLING") # <-- Use app
        def install_thread():
            try:
                pkg_mgr = "dnf" if shutil.which("dnf") else "apt" if shutil.which("apt") else None
                if not pkg_mgr: raise RuntimeError("No known package manager found.")
                res = subprocess.run(["pkexec", pkg_mgr, "install", "-y", package_name], capture_output=False, check=False)
                GLib.idle_add(self._install_complete_callback, res.returncode == 0, dependency_name, package_name)
            except Exception:
                GLib.idle_add(self._install_complete_callback, False, dependency_name, package_name)
        threading.Thread(target=install_thread, daemon=True).start()