# This file contains standalone helper functions that do not
# depend on the UI or application state.

import sys
import os
import json
import time
import shutil
import subprocess
import urllib.request
import urllib.parse
import tarfile
from pathlib import Path
from .exceptions import MissingDependencyError, OperationCanceledError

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

# --- Cross-Platform App & Model Directories ---

# Pin to the v1.0.0 release tag of rhasspy/piper-voices, which uses single-codepoint
# phoneme_id_map entries compatible with the standalone C++ Piper binary (2023.11.14-2).
# Newer 'main' branch models (piper_version 1.5.0+) use multi-codepoint vowel clusters
# that crash the standalone C++ binary.
PIPER_VOICES_REVISION = "v1.0.0"
PIPER_VOICES_BASE_URL = f"https://huggingface.co/rhasspy/piper-voices/resolve/{PIPER_VOICES_REVISION}"
PIPER_VOICES_INDEX_URL = f"{PIPER_VOICES_BASE_URL}/voices.json"
VOICES_CACHE_TTL_SECONDS = 24 * 60 * 60
DEFAULT_VOICE_KEY = "en_GB-alba-medium"


def get_app_data_dir():
    """
    Returns the OS-appropriate application data directory for Sophie:
      - Linux/BSD (GNOME/XDG): $XDG_DATA_HOME/sophie (default ~/.local/share/sophie)
      - macOS: ~/Library/Application Support/Sophie
      - Windows: %LOCALAPPDATA%/Sophie
    """
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "Sophie"
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA")
        if base:
            return Path(base) / "Sophie"
        return Path.home() / "AppData" / "Local" / "Sophie"

    xdg_data = os.environ.get("XDG_DATA_HOME", "").strip()
    base_dir = Path(xdg_data) if xdg_data else (Path.home() / ".local" / "share")
    return base_dir / "sophie"


def get_default_models_dir():
    """Returns the default directory where Piper voice models are stored."""
    return get_app_data_dir() / "models"


def get_voices_cache_path():
    """Returns the cache file path for the HuggingFace Piper voices catalog."""
    return get_app_data_dir() / f"voices_cache_{PIPER_VOICES_REVISION}.json"


def check_model_compatibility(onnx_path):
    """
    Checks whether a downloaded Piper model's .onnx.json config is compatible
    with the standalone C++ Piper binary (which requires single-codepoint keys
    in phoneme_id_map).
    Returns (is_compatible: bool, reason: str).
    """
    json_path = Path(f"{onnx_path}.json")
    if not json_path.is_file():
        return False, "Missing .onnx.json config"
    try:
        data = json.loads(json_path.read_text(encoding="utf-8"))
    except Exception as e:
        return False, f"Invalid .onnx.json config: {e}"

    phoneme_map = data.get("phoneme_id_map") or {}
    multi_cp = [k for k in phoneme_map.keys() if len(k) > 1]
    if multi_cp:
        ver = data.get("piper_version") or "1.5+"
        return (
            False,
            f"Incompatible Piper {ver} model format (multi-codepoint phonemes) — click Re-download",
        )
    return True, ""


# --- Model Catalog & Management ---

def parse_voices_catalog(raw_data):
    """
    Parses the HuggingFace rhasspy/piper-voices voices.json dictionary
    into a sorted list of normalized voice metadata dicts.
    """
    voices = []
    if not isinstance(raw_data, dict):
        return voices

    for key, entry in raw_data.items():
        if not isinstance(entry, dict):
            continue

        files = entry.get("files") or {}
        onnx_rel = None
        json_rel = None
        total_size = 0

        for rel_path, meta in files.items():
            if rel_path.endswith(".onnx") and not rel_path.endswith(".onnx.json"):
                onnx_rel = rel_path
                if isinstance(meta, dict):
                    total_size += int(meta.get("size_bytes") or 0)
            elif rel_path.endswith(".onnx.json"):
                json_rel = rel_path
                if isinstance(meta, dict):
                    total_size += int(meta.get("size_bytes") or 0)

        if not onnx_rel or not json_rel:
            continue

        lang = entry.get("language") or {}
        lang_code = str(lang.get("code") or key.split("-", 1)[0])
        lang_english = str(lang.get("name_english") or lang_code)
        country_english = str(lang.get("country_english") or "")
        lang_native = str(lang.get("name_native") or lang_english)

        voices.append({
            "key": str(entry.get("key") or key),
            "name": str(entry.get("name") or key),
            "quality": str(entry.get("quality") or ""),
            "lang_code": lang_code,
            "lang_english": lang_english,
            "country_english": country_english,
            "lang_native": lang_native,
            "num_speakers": int(entry.get("num_speakers") or 1),
            "onnx_rel_path": onnx_rel,
            "json_rel_path": json_rel,
            "size_bytes": total_size,
        })

    voices.sort(
        key=lambda v: (
            v["lang_english"].lower(),
            v["country_english"].lower(),
            v["name"].lower(),
            v["quality"].lower(),
        )
    )
    return voices


def fetch_voices_catalog(force_refresh=False, timeout=20):
    """
    Fetches the official Piper voices catalog from HuggingFace, using a local
    24-hour JSON cache unless force_refresh=True. Falls back to stale cache if offline.
    """
    cache_path = get_voices_cache_path()
    cached_data = None

    if cache_path.exists():
        try:
            age = time.time() - cache_path.stat().st_mtime
            with cache_path.open("r", encoding="utf-8") as fh:
                cached_data = json.load(fh)
            if not force_refresh and age < VOICES_CACHE_TTL_SECONDS:
                return parse_voices_catalog(cached_data)
        except Exception:
            cached_data = None

    try:
        req = urllib.request.Request(
            PIPER_VOICES_INDEX_URL,
            headers={"User-Agent": "Sophie-TTS/1.0"},
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw_bytes = resp.read()
        data = json.loads(raw_bytes.decode("utf-8"))

        # Persist cache atomically
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_cache = cache_path.with_suffix(".json.tmp")
        tmp_cache.write_bytes(raw_bytes)
        os.replace(tmp_cache, cache_path)

        return parse_voices_catalog(data)
    except Exception as e:
        if cached_data is not None:
            return parse_voices_catalog(cached_data)
        raise RuntimeError(f"Could not fetch Piper voices catalog: {e}")


def build_fallback_voice_entry(voice_key):
    """
    Constructs a download descriptor from a standard Piper voice key
    (e.g. 'en_GB-alba-medium') when the remote catalog isn't loaded.
    Returns None if the key does not match the standard 3-part format.
    """
    parts = voice_key.split("-")
    if len(parts) < 3:
        return None
    lang_code = parts[0]
    quality = parts[-1]
    name = "-".join(parts[1:-1])
    family = lang_code.split("_", 1)[0]
    if not family or not name or not quality:
        return None

    base_rel = f"{family}/{lang_code}/{name}/{quality}"
    return {
        "key": voice_key,
        "name": name,
        "quality": quality,
        "lang_code": lang_code,
        "lang_english": lang_code,
        "country_english": "",
        "lang_native": lang_code,
        "num_speakers": 1,
        "onnx_rel_path": f"{base_rel}/{voice_key}.onnx",
        "json_rel_path": f"{base_rel}/{voice_key}.onnx.json",
        "size_bytes": 0,
    }


def list_installed_models(models_dir=None):
    """
    Lists installed Piper .onnx voice models in models_dir (default: get_default_models_dir()).
    """
    models_dir = Path(models_dir) if models_dir is not None else get_default_models_dir()
    if not models_dir.exists():
        return []

    installed = []
    for onnx_path in sorted(models_dir.glob("*.onnx"), key=lambda p: p.name.lower()):
        if not onnx_path.is_file():
            continue
        json_path = Path(f"{onnx_path}.json")
        size_bytes = onnx_path.stat().st_size
        has_config = json_path.is_file()
        if has_config:
            size_bytes += json_path.stat().st_size
        compatible, compat_note = check_model_compatibility(onnx_path)
        installed.append({
            "key": onnx_path.stem,
            "onnx_path": onnx_path,
            "json_path": json_path,
            "has_config": has_config,
            "compatible": compatible,
            "compatibility_note": compat_note,
            "size_bytes": size_bytes,
        })
    return installed


def _stream_download_file(url, dest_path, filename, on_progress=None, cancel_event=None, timeout=30):
    """Downloads a URL to dest_path atomically via a .part temp file with cancel support."""
    dest_path = Path(dest_path)
    part_path = Path(f"{dest_path}.part")

    req = urllib.request.Request(url, headers={"User-Agent": "Sophie-TTS/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp, part_path.open("wb") as out:
            content_len = resp.headers.get("Content-Length")
            total_size = int(content_len) if content_len and content_len.isdigit() else -1
            downloaded = 0
            if on_progress:
                on_progress(filename, 0, total_size)

            while True:
                if cancel_event is not None and cancel_event.is_set():
                    raise OperationCanceledError("Download cancelled by user.")
                chunk = resp.read(65536)
                if not chunk:
                    break
                out.write(chunk)
                downloaded += len(chunk)
                if on_progress:
                    on_progress(filename, downloaded, total_size)

        os.replace(part_path, dest_path)
    except OperationCanceledError:
        if part_path.exists():
            try:
                part_path.unlink()
            except Exception:
                pass
        raise
    except Exception as e:
        if part_path.exists():
            try:
                part_path.unlink()
            except Exception:
                pass
        raise RuntimeError(f"Failed downloading {filename}: {e}")


def download_voice_model(voice_entry, target_model_dir=None, on_progress=None, cancel_event=None):
    """
    Downloads (or re-downloads) a Piper voice model (.onnx and .onnx.json) into target_model_dir.
    voice_entry: Dict with keys 'key', 'onnx_rel_path', 'json_rel_path'.
    target_model_dir: Path where files are saved (defaults to get_default_models_dir()).
    on_progress: Optional callback(filename, current_bytes, total_bytes).
    cancel_event: Optional threading.Event to cancel the download cleanly.
    Returns the Path to the downloaded .onnx file.
    """
    target_model_dir = Path(target_model_dir) if target_model_dir is not None else get_default_models_dir()
    target_model_dir.mkdir(parents=True, exist_ok=True)

    voice_key = voice_entry["key"]
    onnx_rel = voice_entry["onnx_rel_path"]
    json_rel = voice_entry["json_rel_path"]

    onnx_url = f"{PIPER_VOICES_BASE_URL}/{urllib.parse.quote(onnx_rel, safe='/')}"
    json_url = f"{PIPER_VOICES_BASE_URL}/{urllib.parse.quote(json_rel, safe='/')}"

    onnx_path = target_model_dir / f"{voice_key}.onnx"
    json_path = target_model_dir / f"{voice_key}.onnx.json"

    _stream_download_file(
        onnx_url,
        onnx_path,
        f"{voice_key}.onnx",
        on_progress=on_progress,
        cancel_event=cancel_event,
    )
    _stream_download_file(
        json_url,
        json_path,
        f"{voice_key}.onnx.json",
        on_progress=on_progress,
        cancel_event=cancel_event,
    )

    if not onnx_path.exists() or not json_path.exists():
        raise RuntimeError("Model download incomplete. Files not found after download.")

    return onnx_path


def download_default_model(target_model_dir=None, on_progress=None, cancel_event=None):
    """
    Downloads the default en_GB-alba-medium model and config.
    target_model_dir: Path where the files should be saved (defaults to get_default_models_dir()).
    on_progress: Optional callback(filename, current_bytes, total_bytes).
    Returns the path to the downloaded .onnx file.
    """
    entry = build_fallback_voice_entry(DEFAULT_VOICE_KEY)
    return download_voice_model(
        entry,
        target_model_dir=target_model_dir,
        on_progress=on_progress,
        cancel_event=cancel_event,
    )


def delete_voice_model(onnx_path):
    """
    Deletes a voice model's .onnx file, paired .onnx.json config, and any leftover .part files.
    """
    onnx_path = Path(onnx_path)
    targets = [
        onnx_path,
        Path(f"{onnx_path}.json"),
        Path(f"{onnx_path}.part"),
        Path(f"{onnx_path}.json.part"),
    ]
    for path in targets:
        if path.exists():
            path.unlink()


def format_file_size(num_bytes):
    """Formats a byte count into a human-readable string."""
    if num_bytes is None or num_bytes < 0:
        return "Unknown size"
    value = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024.0 or unit == "GB":
            if unit == "B":
                return f"{int(value)} {unit}"
            return f"{value:.1f} {unit}"
        value /= 1024.0
    return f"{num_bytes} B"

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