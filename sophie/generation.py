# This module defines the GenerationService.
# Its only job is to manage the Piper and FFMPEG processes
# in a separate thread and report back to the UI via callbacks.

import os
import sys
import threading
import subprocess
import tempfile
from pathlib import Path
from datetime import datetime

import gi  # type: ignore
from gi.repository import GLib  # type: ignore

# Local project imports
from . import config
from . import utils
from .exceptions import OperationCanceledError, MissingDependencyError

class GenerationService:
    """Handles audio generation using Piper and FFMPEG in a background thread."""

    def __init__(self):
        self.generation_thread = None
        self.generation_process = None
        self.is_generation_cancelled = False
        self._generation_id = 0
        self.temp_wav = None
        self.temp_mp3 = None

    def _cleanup_temp_files(self):
        """Safely delete temporary files."""
        if self.temp_wav and self.temp_wav.exists():
            try: self.temp_wav.unlink()
            except Exception: pass
        if self.temp_mp3 and self.temp_mp3.exists():
            try: self.temp_mp3.unlink()
            except Exception: pass
        self.temp_wav = None
        self.temp_mp3 = None

    def generate(self, text_to_read, on_step_update, on_complete, on_error, on_cancel):
        """Starts the audio generation thread."""
        if self.generation_thread and self.generation_thread.is_alive():
            self.cancel(wait=True)

        self._cleanup_temp_files() # Clean up old files before starting
        self.is_generation_cancelled = False
        self._generation_id += 1
        gen_id = self._generation_id
        
        # Prepare temp file paths
        pid = os.getpid()
        timestamp = datetime.now().microsecond
        temp_dir = Path(tempfile.gettempdir())
        self.temp_wav = temp_dir / f"piper_tts_{pid}_{gen_id}.wav"
        self.temp_mp3 = temp_dir / f"piper_tts_{pid}_{gen_id}_{timestamp}.mp3"

        self.generation_thread = threading.Thread(
            target=self._generation_thread_target,
            args=(gen_id, text_to_read, on_step_update, on_complete, on_error, on_cancel),
            daemon=True
        )
        self.generation_thread.start()

    def cancel(self, wait=False):
        """Signals the generation thread to cancel."""
        thread = self.generation_thread
        if not thread or not thread.is_alive():
            return

        self.is_generation_cancelled = True
        proc = self.generation_process
        if proc:
            try:
                proc.terminate()
            except Exception as e:
                print(f"Error terminating generation process: {e}", file=sys.stderr)
        if wait:
            thread.join(timeout=2.0)

    def _generation_thread_target(self, gen_id, text, on_step_update, on_complete, on_error, on_cancel):
        """The actual work of generating audio. Runs in a separate thread."""
        temp_wav = self.temp_wav
        temp_mp3 = self.temp_mp3

        def is_stale():
            return gen_id != self._generation_id

        def dispatch(cb, *args):
            if not is_stale():
                GLib.idle_add(cb, *args)
        
        try:
            ffmpeg_path = utils.find_ffmpeg()
            if not ffmpeg_path:
                raise MissingDependencyError("FFMPEG not found. Cannot convert audio.")
            
            if not config.settings:
                raise Exception("GSettings could not be loaded.")
            
            # --- Read ALL paths and settings from GSettings ---
            piper_exe = config.settings.get_string('piper-executable')
            model_path = config.settings.get_string('model-path')
            
            # NEW: Read voice settings
            length_scale = config.settings.get_double('voice-length-scale')
            noise_scale = config.settings.get_double('voice-noise-scale')
            noise_w = config.settings.get_double('voice-noise-w')
            speaker_id = config.settings.get_int('voice-speaker-id')
            
            # Auto-find config from model path
            model_config = f"{model_path}.json"
            
            # Check if paths are valid
            if not Path(piper_exe).exists():
                raise FileNotFoundError(f"Piper executable not found at: {piper_exe}")
            if not Path(model_path).exists():
                raise FileNotFoundError(f"Model file not found at: {model_path}")
            if not Path(model_config).exists():
                raise FileNotFoundError(f"Model config not found at: {model_config}")

            compatible, compat_note = utils.check_model_compatibility(model_path)
            if not compatible:
                raise RuntimeError(
                    f"{compat_note}\n\nOpen Preferences → Models and click Re-download to install the compatible voice model."
                )

            # --- Step 1: Piper (Text to WAV) ---
            dispatch(on_step_update, "1/2: Generating (piper)...")
            
            # UPDATED: Add new voice arguments to the command
            piper_cmd = [
                piper_exe,
                "--model", model_path,
                "--config", model_config,
                "--output_file", str(temp_wav),
                # --- NEW ARGS ---
                "--length_scale", str(length_scale),
                "--noise_scale", str(noise_scale),
                "--noise_w", str(noise_w),
                "--speaker", str(speaker_id)
            ]
            
            proc = subprocess.Popen(piper_cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
            self.generation_process = proc
            try:
                _, stderr_data = proc.communicate(input=text.encode('utf-8'))
            except Exception as e:
                if self.is_generation_cancelled or is_stale():
                    raise OperationCanceledError("Piper cancelled")
                raise e

            return_code = proc.poll()
            if self.is_generation_cancelled or is_stale(): raise OperationCanceledError("Piper cancelled")
            if return_code != 0:
                error_output = stderr_data.decode('utf-8') if stderr_data else "Unknown error"
                raise subprocess.CalledProcessError(return_code, piper_cmd, stderr=error_output)

            if self.is_generation_cancelled or is_stale(): raise OperationCanceledError("Cancelled before ffmpeg")

            # --- Step 2: FFMPEG (WAV to MP3) ---
            dispatch(on_step_update, "2/2: Converting (ffmpeg)...")
            ffmpeg_cmd = [ffmpeg_path, "-i", str(temp_wav), "-codec:a", "libmp3lame", "-q:a", "2", "-y", str(temp_mp3)]
            
            proc = subprocess.Popen(ffmpeg_cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
            self.generation_process = proc
            _, stderr_data = proc.communicate()
            return_code = proc.poll()
            if self.is_generation_cancelled or is_stale(): raise OperationCanceledError("FFMPEG cancelled")
            if return_code != 0:
                error_output = stderr_data.decode('utf-8') if stderr_data else "Unknown error"
                raise subprocess.CalledProcessError(return_code, ffmpeg_cmd, stderr=error_output)

            if not is_stale():
                self.generation_process = None
            # Success!
            dispatch(on_complete, temp_mp3)

        except OperationCanceledError:
            if temp_mp3 and temp_mp3.exists():
                try: temp_mp3.unlink()
                except Exception: pass
            dispatch(on_cancel)
            
        except (FileNotFoundError, subprocess.CalledProcessError, MissingDependencyError) as e:
            stderr_out = e.stderr if hasattr(e, 'stderr') else str(e)
            error_msg = f"Generation ERROR: {stderr_out}\n\nCommand: {' '.join(e.cmd) if hasattr(e, 'cmd') else ''}"
            print(f"Error details: {stderr_out}", file=sys.stderr)
            if temp_mp3 and temp_mp3.exists():
                try: temp_mp3.unlink()
                except Exception: pass
            dispatch(on_error, error_msg)
        except Exception as e:
            error_msg = f"Unknown generation error: {e}"
            print(f"Error details: {e}", file=sys.stderr)
            if temp_mp3 and temp_mp3.exists():
                try: temp_mp3.unlink()
                except Exception: pass
            dispatch(on_error, error_msg)
        finally:
            # Clean up the WAV file, but keep the MP3
            if temp_wav and temp_wav.exists():
                try: temp_wav.unlink()
                except Exception: pass
            
            # Signal that the thread is finished only if no newer generation replaced it
            if not is_stale():
                self.generation_thread = None
                self.generation_process = None