# sophie/ui_settings.py

import os
import sys
import subprocess
import threading
from pathlib import Path

import gi
gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')
from gi.repository import Gtk, Adw, Gio, GLib  # type: ignore

from . import config
from . import utils
from .exceptions import OperationCanceledError


def _escape(text):
    """Escapes text for safe use in Libadwaita Pango-markup titles/subtitles."""
    return GLib.markup_escape_text(str(text), -1)


def _format_voice_title(voice):
    name = voice["name"].replace("_", " ").replace("-", " ").title()
    quality = voice.get("quality") or ""
    return f"{name} ({quality})" if quality else name


def _format_voice_language(voice):
    lang = voice.get("lang_english") or voice.get("lang_code") or ""
    country = voice.get("country_english") or ""
    if country and country.lower() != lang.lower():
        return f"{lang} ({country})"
    return lang


class SophieSettingsWindow(Adw.PreferencesWindow):
    """
    The main preferences window for the application.
    Uses GSettings for General/Voice settings and manages Piper voice models on Page 2.
    """

    DEFAULT_CATALOG_LIMIT = 40

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.set_modal(True)
        self.set_search_enabled(False)
        self.set_title("Preferences")
        self.set_default_size(640, 620)

        self.models_dir = utils.get_default_models_dir()
        self._is_closed = False
        self._catalog = []
        self._catalog_by_key = {}
        self._catalog_loading = False
        self._catalog_error = None
        self._catalog_limit = self.DEFAULT_CATALOG_LIMIT
        self._language_options = ["All Languages"]

        self._downloading = False
        self._download_cancel_event = None

        self._installed_rows = []
        self._catalog_rows = []
        self._model_path_handler_id = None

        self._build_general_page()
        self._build_models_page()

        if config.settings:
            self._model_path_handler_id = config.settings.connect(
                "changed::model-path", self._on_model_path_changed
            )

        self.connect("close-request", self._on_window_close_request)

        # Populate installed models right away and fetch catalog asynchronously
        self._refresh_installed_models()
        self._load_voices_catalog(force_refresh=False)

    # ------------------------------------------------------------------
    # Page 1: General Settings
    # ------------------------------------------------------------------
    def _build_general_page(self):
        page1 = Adw.PreferencesPage.new()
        page1.set_title("General")
        page1.set_icon_name("preferences-system-symbolic")
        self.add(page1)

        # Group for Piper paths
        path_group = Adw.PreferencesGroup.new()
        path_group.set_title("Paths")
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

        config.settings.bind(
            "piper-executable",
            self.piper_exe_row,
            "text",
            Gio.SettingsBindFlags.DEFAULT,
        )
        config.settings.bind(
            "model-path",
            self.model_path_row,
            "text",
            Gio.SettingsBindFlags.DEFAULT,
        )

        # Voice Characteristics Group
        voice_group = Adw.PreferencesGroup.new()
        voice_group.set_title("Voice Characteristics")
        voice_group.set_description("Fine-tune the voice generation")
        page1.add(voice_group)

        # Length Scale (Speed)
        self.length_adj = Gtk.Adjustment.new(
            config.settings.get_double("voice-length-scale"),
            0.1,
            2.0,
            0.1,
            0.5,
            0,
        )
        self.length_row = Adw.SpinRow()
        self.length_row.set_title("Voice Speed (Length Scale)")
        self.length_row.set_subtitle("Lower is faster (Default: 1.0)")
        self.length_row.set_adjustment(self.length_adj)
        self.length_row.set_digits(1)
        voice_group.add(self.length_row)

        # Noise Scale (Expressiveness)
        self.noise_s_adj = Gtk.Adjustment.new(
            config.settings.get_double("voice-noise-scale"),
            0.0,
            1.0,
            0.1,
            0.2,
            0,
        )
        self.noise_s_row = Adw.SpinRow()
        self.noise_s_row.set_title("Expressiveness (Noise Scale)")
        self.noise_s_row.set_subtitle("Default: 0.667")
        self.noise_s_row.set_adjustment(self.noise_s_adj)
        self.noise_s_row.set_digits(2)
        voice_group.add(self.noise_s_row)

        # Noise W (Phoneme Variation)
        self.noise_w_adj = Gtk.Adjustment.new(
            config.settings.get_double("voice-noise-w"),
            0.0,
            1.0,
            0.1,
            0.2,
            0,
        )
        self.noise_w_row = Adw.SpinRow()
        self.noise_w_row.set_title("Phoneme Variation (Noise W)")
        self.noise_w_row.set_subtitle("Default: 0.8")
        self.noise_w_row.set_adjustment(self.noise_w_adj)
        self.noise_w_row.set_digits(2)
        voice_group.add(self.noise_w_row)

        # Speaker ID
        self.speaker_adj = Gtk.Adjustment.new(
            config.settings.get_int("voice-speaker-id"),
            0,
            99,
            1,
            5,
            0,
        )
        self.speaker_row = Adw.SpinRow()
        self.speaker_row.set_title("Speaker ID")
        self.speaker_row.set_subtitle("For multi-speaker models (Default: 0)")
        self.speaker_row.set_adjustment(self.speaker_adj)
        self.speaker_row.set_digits(0)
        voice_group.add(self.speaker_row)

        config.settings.bind(
            "voice-length-scale", self.length_adj, "value", Gio.SettingsBindFlags.DEFAULT
        )
        config.settings.bind(
            "voice-noise-scale", self.noise_s_adj, "value", Gio.SettingsBindFlags.DEFAULT
        )
        config.settings.bind(
            "voice-noise-w", self.noise_w_adj, "value", Gio.SettingsBindFlags.DEFAULT
        )
        config.settings.bind(
            "voice-speaker-id", self.speaker_adj, "value", Gio.SettingsBindFlags.DEFAULT
        )

    # ------------------------------------------------------------------
    # Page 2: Models Management & Downloads
    # ------------------------------------------------------------------
    def _build_models_page(self):
        page2 = Adw.PreferencesPage.new()
        page2.set_title("Models")
        page2.set_icon_name("folder-download-symbolic")
        self.add(page2)

        # --- Group 1: Storage & Live Download Progress ---
        storage_group = Adw.PreferencesGroup.new()
        storage_group.set_title("Model Storage")
        page2.add(storage_group)

        folder_row = Adw.ActionRow.new()
        folder_row.set_title("Models Folder")
        folder_row.set_subtitle(_escape(str(self.models_dir)))
        open_folder_btn = Gtk.Button.new_from_icon_name("folder-open-symbolic")
        open_folder_btn.set_valign(Gtk.Align.CENTER)
        open_folder_btn.set_tooltip_text("Open models folder")
        open_folder_btn.connect("clicked", self._on_open_models_folder)
        folder_row.add_suffix(open_folder_btn)
        storage_group.add(folder_row)

        # Live download progress row (hidden when idle)
        self.download_status_row = Adw.ActionRow.new()
        self.download_status_row.set_title("Downloading...")
        self.download_status_row.set_visible(False)

        progress_box = Gtk.Box.new(Gtk.Orientation.HORIZONTAL, 8)
        progress_box.set_valign(Gtk.Align.CENTER)

        self.download_progress_bar = Gtk.ProgressBar.new()
        self.download_progress_bar.set_size_request(160, -1)
        self.download_progress_bar.set_valign(Gtk.Align.CENTER)
        self.download_progress_bar.set_show_text(True)
        progress_box.append(self.download_progress_bar)

        self.download_cancel_btn = Gtk.Button.new_from_icon_name("process-stop-symbolic")
        self.download_cancel_btn.set_valign(Gtk.Align.CENTER)
        self.download_cancel_btn.set_tooltip_text("Cancel download")
        self.download_cancel_btn.add_css_class("destructive-action")
        self.download_cancel_btn.connect("clicked", self._on_cancel_download)
        progress_box.append(self.download_cancel_btn)

        self.download_status_row.add_suffix(progress_box)
        storage_group.add(self.download_status_row)

        # --- Group 2: Installed Models ---
        self.installed_group = Adw.PreferencesGroup.new()
        self.installed_group.set_title("Installed Models")
        self.installed_group.set_description(
            "Select an active voice, re-download it, or delete it from disk"
        )
        page2.add(self.installed_group)

        # --- Group 3: Download New Models (Piper Catalog) ---
        self.catalog_group = Adw.PreferencesGroup.new()
        self.catalog_group.set_title("Download New Models")
        self.catalog_group.set_description("Official Piper voices from Hugging Face")

        self.refresh_catalog_btn = Gtk.Button.new_from_icon_name("view-refresh-symbolic")
        self.refresh_catalog_btn.set_valign(Gtk.Align.CENTER)
        self.refresh_catalog_btn.set_tooltip_text("Refresh voices catalog")
        self.refresh_catalog_btn.add_css_class("flat")
        self.refresh_catalog_btn.connect(
            "clicked", lambda _b: self._load_voices_catalog(force_refresh=True)
        )
        self.catalog_group.set_header_suffix(self.refresh_catalog_btn)
        page2.add(self.catalog_group)

        # Language filter ComboRow
        self.language_combo = Adw.ComboRow.new()
        self.language_combo.set_title("Language")
        self.language_combo.set_model(Gtk.StringList.new(self._language_options))
        self.language_combo.set_selected(0)
        self.language_combo.connect("notify::selected", self._on_filter_changed)
        self.catalog_group.add(self.language_combo)

        # Search EntryRow
        self.search_entry = Adw.EntryRow.new()
        self.search_entry.set_title("Search voices (name, language, quality)")
        self.search_entry.connect("changed", self._on_filter_changed)
        self.catalog_group.add(self.search_entry)

    # ------------------------------------------------------------------
    # Lifecycle & Helpers
    # ------------------------------------------------------------------
    def _on_window_close_request(self, _window):
        self._is_closed = True
        if self._download_cancel_event is not None:
            self._download_cancel_event.set()
        if self._model_path_handler_id is not None and config.settings:
            try:
                config.settings.disconnect(self._model_path_handler_id)
            except Exception:
                pass
            self._model_path_handler_id = None
        return False

    def _on_model_path_changed(self, _settings, _key):
        if not self._is_closed:
            self._refresh_installed_models()

    def _show_toast(self, message):
        if self._is_closed:
            return
        try:
            self.add_toast(Adw.Toast.new(message))
        except Exception:
            pass

    def _on_open_models_folder(self, _button):
        try:
            self.models_dir.mkdir(parents=True, exist_ok=True)
            if sys.platform == "win32":
                os.startfile(str(self.models_dir))  # type: ignore[attr-defined]
            elif sys.platform == "darwin":
                subprocess.Popen(["open", str(self.models_dir)])
            else:
                try:
                    Gio.AppInfo.launch_default_for_uri(self.models_dir.as_uri(), None)
                except Exception:
                    subprocess.Popen(["xdg-open", str(self.models_dir)])
        except Exception as e:
            self._show_error_dialog("Could Not Open Folder", str(e))

    def _show_error_dialog(self, title, body):
        if self._is_closed:
            return
        dialog = Adw.MessageDialog(
            transient_for=self,
            heading=title,
            body=body,
        )
        dialog.add_response("ok", "OK")
        dialog.set_default_response("ok")
        dialog.set_close_response("ok")
        dialog.connect("response", lambda d, _r: d.close())
        dialog.present()

    def _get_active_model_path(self):
        if not config.settings:
            return None
        raw = config.settings.get_string("model-path").strip()
        if not raw:
            return None
        try:
            return Path(raw).resolve()
        except Exception:
            return Path(raw)

    def _clear_rows(self, group, row_list):
        for row in row_list:
            group.remove(row)
        row_list.clear()

    # ------------------------------------------------------------------
    # Installed Models List
    # ------------------------------------------------------------------
    def _refresh_installed_models(self):
        if self._is_closed:
            return
        self._clear_rows(self.installed_group, self._installed_rows)

        installed = utils.list_installed_models(self.models_dir)
        active_path = self._get_active_model_path()

        # Include an active model living in a custom/legacy path if it exists on disk
        installed_resolved = set()
        for m in installed:
            try:
                installed_resolved.add(m["onnx_path"].resolve())
            except Exception:
                installed_resolved.add(m["onnx_path"])

        if active_path and active_path.is_file() and active_path not in installed_resolved:
            json_path = Path(f"{active_path}.json")
            size_bytes = active_path.stat().st_size
            has_config = json_path.is_file()
            if has_config:
                size_bytes += json_path.stat().st_size
            compatible, compat_note = utils.check_model_compatibility(active_path)
            installed.insert(
                0,
                {
                    "key": active_path.stem,
                    "onnx_path": active_path,
                    "json_path": json_path,
                    "has_config": has_config,
                    "compatible": compatible,
                    "compatibility_note": compat_note,
                    "size_bytes": size_bytes,
                    "custom_location": True,
                },
            )

        if not installed:
            empty_row = Adw.ActionRow.new()
            empty_row.set_title("No models installed")
            empty_row.set_subtitle("Download a voice model from the catalog below.")
            empty_row.set_activatable(False)
            self.installed_group.add(empty_row)
            self._installed_rows.append(empty_row)
            return

        for model in installed:
            onnx_path = model["onnx_path"]
            key = model["key"]
            has_config = model["has_config"]
            is_custom = model.get("custom_location", False)

            try:
                is_active = active_path is not None and onnx_path.resolve() == active_path
            except Exception:
                is_active = active_path is not None and onnx_path == active_path

            catalog_entry = self._catalog_by_key.get(key)
            title = _format_voice_title(catalog_entry) if catalog_entry else key

            subtitle_parts = []
            if is_active:
                subtitle_parts.append("Active")
            if catalog_entry:
                lang_str = _format_voice_language(catalog_entry)
                if lang_str:
                    subtitle_parts.append(lang_str)
            subtitle_parts.append(key)
            subtitle_parts.append(utils.format_file_size(model["size_bytes"]))
            if not has_config:
                subtitle_parts.append("Missing .onnx.json")
            elif not model.get("compatible", True):
                subtitle_parts.append(model.get("compatibility_note") or "Incompatible — click Re-download")
            if is_custom:
                subtitle_parts.append(f"Custom folder: {onnx_path.parent}")

            row = Adw.ActionRow.new()
            row.set_title(_escape(title))
            row.set_subtitle(_escape(" • ".join(subtitle_parts)))

            btn_box = Gtk.Box.new(Gtk.Orientation.HORIZONTAL, 6)
            btn_box.set_valign(Gtk.Align.CENTER)

            # Use / Active button
            if is_active:
                use_btn = Gtk.Button.new_with_label("Active")
                use_btn.set_sensitive(False)
                use_btn.add_css_class("flat")
            else:
                use_btn = Gtk.Button.new_with_label("Use")
                use_btn.set_tooltip_text("Set as active voice model")
                use_btn.set_sensitive(has_config and not self._downloading)
                use_btn.connect("clicked", self._on_use_model_clicked, onnx_path)
            btn_box.append(use_btn)

            # Re-download button
            redownload_entry = catalog_entry or utils.build_fallback_voice_entry(key)
            redownload_btn = Gtk.Button.new_from_icon_name("view-refresh-symbolic")
            redownload_btn.set_tooltip_text("Re-download model")
            redownload_btn.set_sensitive(
                redownload_entry is not None and not self._downloading
            )
            if redownload_entry is not None:
                redownload_btn.connect(
                    "clicked",
                    self._on_confirm_redownload,
                    redownload_entry,
                    is_active,
                )
            btn_box.append(redownload_btn)

            # Delete button
            delete_btn = Gtk.Button.new_from_icon_name("user-trash-symbolic")
            delete_btn.set_tooltip_text("Delete model")
            delete_btn.add_css_class("destructive-action")
            delete_btn.set_sensitive(not self._downloading)
            delete_btn.connect("clicked", self._on_confirm_delete_model, model, is_active)
            btn_box.append(delete_btn)

            row.add_suffix(btn_box)
            self.installed_group.add(row)
            self._installed_rows.append(row)

    def _on_use_model_clicked(self, _button, onnx_path):
        if config.settings:
            config.settings.set_string("model-path", str(onnx_path))
            self._show_toast(f"Active model set to {onnx_path.stem}")
            self._refresh_installed_models()

    def _on_confirm_delete_model(self, _button, model, is_active):
        key = model["key"]
        size_str = utils.format_file_size(model["size_bytes"])
        extra = "\n\nThis is currently your active voice model." if is_active else ""

        dialog = Adw.MessageDialog(
            transient_for=self,
            heading="Delete Voice Model?",
            body=f"Remove '{key}' ({size_str}) from disk?{extra}",
        )
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("delete", "Delete")
        dialog.set_response_appearance("delete", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_default_response("cancel")
        dialog.set_close_response("cancel")

        def on_response(d, response):
            d.close()
            if response == "delete":
                self._delete_model(model, is_active)

        dialog.connect("response", on_response)
        dialog.present()

    def _delete_model(self, model, was_active):
        onnx_path = model["onnx_path"]
        key = model["key"]
        try:
            utils.delete_voice_model(onnx_path)
        except Exception as e:
            self._show_error_dialog("Delete Failed", f"Could not delete '{key}':\n{e}")
            return

        if was_active and config.settings:
            remaining = [
                m for m in utils.list_installed_models(self.models_dir) if m["has_config"]
            ]
            if remaining:
                config.settings.set_string("model-path", str(remaining[0]["onnx_path"]))
            else:
                config.settings.set_string("model-path", "")

        self._show_toast(f"Deleted {key}")
        self._refresh_installed_models()
        self._refresh_catalog_rows()

    def _on_confirm_redownload(self, _button, voice_entry, activate_after=False):
        key = voice_entry["key"]
        dialog = Adw.MessageDialog(
            transient_for=self,
            heading="Re-download Voice Model?",
            body=f"Download a fresh copy of '{key}' to:\n{self.models_dir}",
        )
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("redownload", "Re-download")
        dialog.set_response_appearance("redownload", Adw.ResponseAppearance.SUGGESTED)
        dialog.set_default_response("redownload")
        dialog.set_close_response("cancel")

        def on_response(d, response):
            d.close()
            if response == "redownload":
                self._start_model_download(voice_entry, activate_after=activate_after)

        dialog.connect("response", on_response)
        dialog.present()

    # ------------------------------------------------------------------
    # Remote Voices Catalog
    # ------------------------------------------------------------------
    def _load_voices_catalog(self, force_refresh=False):
        if self._catalog_loading:
            return
        self._catalog_loading = True
        self._catalog_error = None
        self.refresh_catalog_btn.set_sensitive(False)
        self._refresh_catalog_rows()

        def worker():
            try:
                voices = utils.fetch_voices_catalog(force_refresh=force_refresh)
                GLib.idle_add(self._on_catalog_loaded, voices, None)
            except Exception as e:
                GLib.idle_add(self._on_catalog_loaded, None, str(e))

        threading.Thread(target=worker, daemon=True).start()

    def _on_catalog_loaded(self, voices, error_msg):
        if self._is_closed:
            return False
        self._catalog_loading = False
        self.refresh_catalog_btn.set_sensitive(True)

        if error_msg is not None:
            self._catalog_error = error_msg
            self._refresh_catalog_rows()
            return False

        self._catalog = voices or []
        self._catalog_by_key = {v["key"]: v for v in self._catalog}
        self._catalog_limit = self.DEFAULT_CATALOG_LIMIT

        # Populate language dropdown while preserving selection if possible
        prev_lang = self._get_selected_language()
        langs = sorted({v["lang_english"] for v in self._catalog if v.get("lang_english")})
        self._language_options = ["All Languages"] + langs
        self.language_combo.set_model(Gtk.StringList.new(self._language_options))
        if prev_lang in self._language_options:
            self.language_combo.set_selected(self._language_options.index(prev_lang))
        else:
            self.language_combo.set_selected(0)

        self._refresh_installed_models()
        self._refresh_catalog_rows()
        return False

    def _get_selected_language(self):
        idx = self.language_combo.get_selected()
        if 0 <= idx < len(self._language_options):
            return self._language_options[idx]
        return "All Languages"

    def _on_filter_changed(self, *_args):
        self._catalog_limit = self.DEFAULT_CATALOG_LIMIT
        self._refresh_catalog_rows()

    def _refresh_catalog_rows(self):
        if self._is_closed:
            return
        self._clear_rows(self.catalog_group, self._catalog_rows)

        if self._catalog_loading:
            loading_row = Adw.ActionRow.new()
            loading_row.set_title("Loading voices catalog...")
            loading_row.set_subtitle("Fetching available Piper models from Hugging Face...")
            spinner = Gtk.Spinner.new()
            spinner.set_valign(Gtk.Align.CENTER)
            spinner.start()
            loading_row.add_suffix(spinner)
            self.catalog_group.add(loading_row)
            self._catalog_rows.append(loading_row)
            return

        if self._catalog_error:
            err_row = Adw.ActionRow.new()
            err_row.set_title("Could not load voices catalog")
            err_row.set_subtitle(_escape(self._catalog_error))
            retry_btn = Gtk.Button.new_with_label("Retry")
            retry_btn.set_valign(Gtk.Align.CENTER)
            retry_btn.connect("clicked", lambda _b: self._load_voices_catalog(force_refresh=True))
            err_row.add_suffix(retry_btn)
            self.catalog_group.add(err_row)
            self._catalog_rows.append(err_row)
            return

        selected_lang = self._get_selected_language()
        query = self.search_entry.get_text().strip().lower()

        filtered = []
        for voice in self._catalog:
            if selected_lang != "All Languages" and voice["lang_english"] != selected_lang:
                continue
            if query:
                haystack = " ".join(
                    [
                        voice["key"],
                        voice["name"],
                        voice["quality"],
                        voice["lang_code"],
                        voice["lang_english"],
                        voice["country_english"],
                        voice["lang_native"],
                    ]
                ).lower()
                if query not in haystack:
                    continue
            filtered.append(voice)

        if not filtered:
            empty_row = Adw.ActionRow.new()
            empty_row.set_title("No matching voices")
            empty_row.set_subtitle("Try a different language filter or search term.")
            self.catalog_group.add(empty_row)
            self._catalog_rows.append(empty_row)
            return

        installed_keys = {
            m["key"] for m in utils.list_installed_models(self.models_dir) if m["has_config"]
        }

        visible_items = filtered[: self._catalog_limit]
        for voice in visible_items:
            key = voice["key"]
            is_installed = key in installed_keys

            subtitle_parts = [_format_voice_language(voice), key]
            if voice["size_bytes"] > 0:
                subtitle_parts.append(utils.format_file_size(voice["size_bytes"]))
            if voice["num_speakers"] > 1:
                subtitle_parts.append(f"{voice['num_speakers']} speakers")

            row = Adw.ActionRow.new()
            row.set_title(_escape(_format_voice_title(voice)))
            row.set_subtitle(_escape(" • ".join(p for p in subtitle_parts if p)))

            btn_box = Gtk.Box.new(Gtk.Orientation.HORIZONTAL, 6)
            btn_box.set_valign(Gtk.Align.CENTER)

            if is_installed:
                badge = Gtk.Label.new("Installed")
                badge.add_css_class("dim-label")
                btn_box.append(badge)

                redl_btn = Gtk.Button.new_from_icon_name("view-refresh-symbolic")
                redl_btn.set_tooltip_text("Re-download model")
                redl_btn.set_sensitive(not self._downloading)
                redl_btn.connect("clicked", self._on_confirm_redownload, voice, False)
                btn_box.append(redl_btn)
            else:
                dl_btn = Gtk.Button.new_with_label("Download")
                dl_btn.add_css_class("suggested-action")
                dl_btn.set_tooltip_text(f"Download {key}")
                dl_btn.set_sensitive(not self._downloading)
                dl_btn.connect(
                    "clicked", lambda _b, v=voice: self._start_model_download(v, activate_after=False)
                )
                btn_box.append(dl_btn)

            row.add_suffix(btn_box)
            self.catalog_group.add(row)
            self._catalog_rows.append(row)

        if len(filtered) > len(visible_items):
            remaining_count = len(filtered) - len(visible_items)
            more_row = Adw.ActionRow.new()
            more_row.set_title(f"Showing {len(visible_items)} of {len(filtered)} voices")
            more_row.set_subtitle("Filter by language or search, or load the rest.")
            show_all_btn = Gtk.Button.new_with_label(f"Show {remaining_count} More")
            show_all_btn.set_valign(Gtk.Align.CENTER)
            show_all_btn.connect("clicked", self._on_show_all_catalog, len(filtered))
            more_row.add_suffix(show_all_btn)
            self.catalog_group.add(more_row)
            self._catalog_rows.append(more_row)

    def _on_show_all_catalog(self, _button, total_count):
        self._catalog_limit = total_count
        self._refresh_catalog_rows()

    # ------------------------------------------------------------------
    # Model Download / Re-download Worker
    # ------------------------------------------------------------------
    def _start_model_download(self, voice_entry, activate_after=False):
        if self._downloading:
            return

        self._downloading = True
        self._download_cancel_event = threading.Event()
        key = voice_entry["key"]

        self.download_status_row.set_title(_escape(f"Downloading {key}..."))
        self.download_status_row.set_subtitle("Starting download...")
        self.download_progress_bar.set_fraction(0.0)
        self.download_progress_bar.set_text("0%")
        self.download_status_row.set_visible(True)
        self.download_cancel_btn.set_sensitive(True)

        self._refresh_installed_models()
        self._refresh_catalog_rows()

        cancel_event = self._download_cancel_event

        def worker():
            try:
                def on_progress(filename, current, total):
                    GLib.idle_add(self._on_download_progress, filename, current, total)

                onnx_path = utils.download_voice_model(
                    voice_entry,
                    target_model_dir=self.models_dir,
                    on_progress=on_progress,
                    cancel_event=cancel_event,
                )
                GLib.idle_add(
                    self._on_download_finished,
                    str(onnx_path),
                    key,
                    activate_after,
                    None,
                    False,
                )
            except OperationCanceledError:
                GLib.idle_add(self._on_download_finished, None, key, False, None, True)
            except Exception as e:
                GLib.idle_add(self._on_download_finished, None, key, False, str(e), False)

        threading.Thread(target=worker, daemon=True).start()

    def _on_cancel_download(self, _button):
        if self._download_cancel_event is not None:
            self._download_cancel_event.set()
            self.download_cancel_btn.set_sensitive(False)
            self.download_status_row.set_subtitle("Cancelling...")

    def _on_download_progress(self, filename, current, total):
        if self._is_closed or not self._downloading:
            return False
        if total and total > 0:
            frac = min(max(current / total, 0.0), 1.0)
            self.download_progress_bar.set_fraction(frac)
            self.download_progress_bar.set_text(f"{int(frac * 100)}%")
            self.download_status_row.set_subtitle(
                _escape(
                    f"{filename} ({utils.format_file_size(current)} / {utils.format_file_size(total)})"
                )
            )
        else:
            self.download_progress_bar.pulse()
            self.download_progress_bar.set_text("...")
            self.download_status_row.set_subtitle(
                _escape(f"{filename} ({utils.format_file_size(current)})")
            )
        return False

    def _on_download_finished(self, onnx_path_str, key, activate_after, error_msg, cancelled):
        if self._is_closed:
            return False

        self._downloading = False
        self._download_cancel_event = None
        self.download_status_row.set_visible(False)

        if cancelled:
            self._show_toast(f"Cancelled download of {key}")
        elif error_msg:
            self._show_error_dialog("Download Failed", f"Could not download '{key}':\n{error_msg}")
        elif onnx_path_str:
            # Automatically select the downloaded model if requested or if no valid model is active
            active = self._get_active_model_path()
            active_valid = (
                active is not None
                and active.is_file()
                and Path(f"{active}.json").is_file()
            )
            if config.settings and (activate_after or not active_valid):
                config.settings.set_string("model-path", onnx_path_str)
            self._show_toast(f"Downloaded {key}")

        self._refresh_installed_models()
        self._refresh_catalog_rows()
        return False
