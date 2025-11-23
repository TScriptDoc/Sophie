# This file contains standalone helper functions that do not
# depend on the UI or application state.

import sys
import os
import shutil
import subprocess
import urllib.request
import tarfile
from pathlib import Path
from .exceptions import MissingDependencyError

# --- System Tool Finders ---

def find_xclip():
    """Returns the path to 'xclip' or None."""
    return shutil.which("xclip")

def find_mpv():
    """Returns the path to 'mpv' or None."""
    return shutil.which("mpv")

def find_ffmpeg():
    """Returns the path to 'ffmpeg' or None."""
    return shutil.which("ffmpeg")

# --- Piper Downloader ---

def download_and_extract_piper(target_dir, on_progress=None):
    """
    Downloads the latest Piper binary for Linux x86_64 and extracts it.
    target_dir: Path object where the 'piper' folder should end up.
    on_progress: Optional callback(current_bytes, total_bytes) for UI updates.
    Returns the path to the extracted piper executable.
    """
    # URL for the specific standalone binary release
    PIPER_URL = "https://github.com/rhasspy/piper/releases/download/2023.11.14-2/piper_linux_x86_64.tar.gz"
    
    target_dir = Path(target_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    tar_path = target_dir / "piper_linux_x86_64.tar.gz"

    # 1. Download
    # --- FIX: Define the report_hook function ---
    def report_hook(block_num, block_size, total_size):
        if on_progress:
            downloaded = block_num * block_size
            # Report total_size as -1 if not known, UI can show indeterminate
            on_progress(downloaded, total_size if total_size > 0 else -1)

    try:
        urllib.request.urlretrieve(PIPER_URL, tar_path, reporthook=report_hook)
    except Exception as e:
        raise RuntimeError(f"Download failed: {e}")

    # 2. Extract
    try:
        with tarfile.open(tar_path, "r:gz") as tar:
            tar.extractall(path=target_dir)
    except Exception as e:
        raise RuntimeError(f"Extraction failed: {e}")
    finally:
        if tar_path.exists():
            tar_path.unlink() # Clean up the .tar.gz file

    # 3. Find executable
    piper_exe = target_dir / "piper" / "piper"
    if not piper_exe.exists():
        raise RuntimeError("Piper executable not found after extraction.")
    
    # Make sure it's executable
    piper_exe.chmod(piper_exe.stat().st_mode | 0o111)
    
    return piper_exe

# --- NEW: Model Downloader ---

def download_default_model(target_model_dir, on_progress=None):
    """
    Downloads the default en_GB-alba-medium model and config.
    target_model_dir: Path object where the files should be saved.
    on_progress: Optional callback(filename, current_bytes, total_bytes).
    Returns the path to the extracted .onnx file.
    """
    MODEL_VOICE_PATH = "en/en_GB/alba/medium"
    MODEL_NAME = "en_GB-alba-medium"
    MODEL_BASE_URL = f"https://huggingface.co/rhasspy/piper-voices/resolve/main/{MODEL_VOICE_PATH}"
    
    MODEL_URL = f"{MODEL_BASE_URL}/{MODEL_NAME}.onnx"
    CONFIG_URL = f"{MODEL_BASE_URL}/{MODEL_NAME}.onnx.json"

    target_model_dir = Path(target_model_dir)
    target_model_dir.mkdir(parents=True, exist_ok=True)
    
    onnx_path = target_model_dir / f"{MODEL_NAME}.onnx"
    json_path = target_model_dir / f"{MODEL_NAME}.onnx.json"

    def report_hook(filename, block_num, block_size, total_size):
        if on_progress:
            downloaded = block_num * block_size
            on_progress(filename, downloaded, total_size if total_size > 0 else -1)

    try:
        # Download Model
        urllib.request.urlretrieve(
            MODEL_URL, 
            onnx_path, 
            reporthook=lambda b, bs, t: report_hook(f"{MODEL_NAME}.onnx", b, bs, t)
        )
        # Download Config
        urllib.request.urlretrieve(
            CONFIG_URL, 
            json_path, 
            reporthook=lambda b, bs, t: report_hook(f"{MODEL_NAME}.onnx.json", b, bs, t)
        )
    except Exception as e:
        raise RuntimeError(f"Model download failed: {e}")

    if not onnx_path.exists() or not json_path.exists():
        raise RuntimeError("Model download incomplete. Files not found after download.")

    return onnx_path

# --- Text Retrieval ---

def get_selected_text():
    """
    Try to retrieve highlighted text (primary) or clipboard using xclip.
    Returns empty string if nothing found. Raises MissingDependencyError if xclip missing.
    """
    xclip_path = find_xclip()
    if not xclip_path:
        raise MissingDependencyError("'xclip' is not installed or not in PATH.")

    try:
        result = subprocess.run([xclip_path, '-o', '-selection', 'primary'],
                                 capture_output=True, text=True, check=False)
        text = result.stdout.strip()
        if text:
            return text

        result = subprocess.run([xclip_path, '-o', '-selection', 'clipboard'],
                                 capture_output=True, text=True, check=False)
        text = result.stdout.strip()
        return text if text else ""
    except FileNotFoundError:
        raise MissingDependencyError("'xclip' is not installed or not in PATH. Install it to enable text selection functionality.")
    except Exception as e:
        print(f"Error while fetching text with xclip: {e}", file=sys.stderr)
        return ""

# --- Formatting ---

def format_time(seconds):
    """Formats seconds into MM:SS string."""
    if seconds is None or seconds < 0:
        return "00:00"
    minutes = int(seconds // 60)
    seconds = int(seconds % 60)
    return f"{minutes:02d}:{seconds:02d}"