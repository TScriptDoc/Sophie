#!/usr/bin/env bash
set -euo pipefail

# Resolve the directory containing this script so it works from any location
APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$APP_DIR"

VENV_DIR="$APP_DIR/venv"
VENV_PYTHON="$VENV_DIR/bin/python3"
REQ_FILE="$APP_DIR/requirements.txt"
SCHEMA_ID="com.sophie.ttsplayer"
SCHEMA_FILE="$APP_DIR/${SCHEMA_ID}.gschema.xml"
SCHEMA_DIR="$VENV_DIR/share/glib-2.0/schemas"
STAMP_FILE="$VENV_DIR/.sophie-setup-stamp"

CHECK_ONLY=0
NON_INTERACTIVE=0
APP_ARGS=()

while [ "$#" -gt 0 ]; do
    case "$1" in
        --check-only)
            CHECK_ONLY=1
            shift
            ;;
        --non-interactive)
            NON_INTERACTIVE=1
            shift
            ;;
        --)
            shift
            APP_ARGS+=("$@")
            break
            ;;
        *)
            APP_ARGS+=("$1")
            shift
            ;;
    esac
done

LOG_FILE="$(mktemp "${TMPDIR:-/tmp}/sophie-setup.XXXXXX.log")"
RUN_LOG=""
PROGRESS_FIFO=""
PROGRESS_PID=""

close_progress() {
    if [ -n "$PROGRESS_PID" ]; then
        exec 3>&- 2>/dev/null || true
        kill "$PROGRESS_PID" 2>/dev/null || true
        wait "$PROGRESS_PID" 2>/dev/null || true
        PROGRESS_PID=""
    fi
    if [ -n "$PROGRESS_FIFO" ]; then
        rm -f "$PROGRESS_FIFO" 2>/dev/null || true
        PROGRESS_FIFO=""
    fi
}

cleanup() {
    close_progress
    [ -n "$LOG_FILE" ] && rm -f "$LOG_FILE" 2>/dev/null || true
    [ -n "$RUN_LOG" ] && rm -f "$RUN_LOG" 2>/dev/null || true
}
trap cleanup EXIT

log() {
    printf '[%s] [Sophie] %s\n' "$(date '+%H:%M:%S')" "$*" >> "$LOG_FILE"
    if [ "$NON_INTERACTIVE" -eq 1 ] || ! has_gui; then
        printf '[Sophie] %s\n' "$*" >&2
    fi
}

warn() {
    printf '[%s] [Sophie] Warning: %s\n' "$(date '+%H:%M:%S')" "$*" >> "$LOG_FILE"
    if [ "$NON_INTERACTIVE" -eq 1 ] || ! has_gui; then
        printf '[Sophie] Warning: %s\n' "$*" >&2
    fi
}

err() {
    printf '[%s] [Sophie] Error: %s\n' "$(date '+%H:%M:%S')" "$*" >> "$LOG_FILE"
    if [ "$NON_INTERACTIVE" -eq 1 ] || ! has_gui; then
        printf '[Sophie] Error: %s\n' "$*" >&2
    fi
}

has_gui() {
    [ "$NON_INTERACTIVE" -eq 0 ] && { [ -n "${DISPLAY:-}" ] || [ -n "${WAYLAND_DISPLAY:-}" ]; }
}

is_flatpak_sandbox() {
    [ -f /.flatpak-info ] || [ "${container:-}" = "flatpak" ]
}

notify_user() {
    local title="$1"
    local body="$2"
    local urgency="${3:-normal}"
    if has_gui && command -v notify-send >/dev/null 2>&1; then
        notify-send -u "$urgency" "$title" "$body" >/dev/null 2>&1 || true
    fi
}

resolve_system_python() {
    # Prefer /usr/bin/python3 so native distro PyGObject (python3-gobject) matches
    if [ -x /usr/bin/python3 ]; then
        printf '%s\n' "/usr/bin/python3"
    elif command -v python3 >/dev/null 2>&1; then
        command -v python3
    else
        printf '\n'
    fi
}

detect_pkg_manager() {
    if command -v dnf >/dev/null 2>&1; then
        printf '%s\n' "dnf"
    elif command -v dnf5 >/dev/null 2>&1; then
        printf '%s\n' "dnf5"
    elif command -v apt-get >/dev/null 2>&1; then
        printf '%s\n' "apt"
    elif command -v pacman >/dev/null 2>&1; then
        printf '%s\n' "pacman"
    elif command -v zypper >/dev/null 2>&1; then
        printf '%s\n' "zypper"
    else
        printf '\n'
    fi
}

run_privileged() {
    if [ "${EUID:-$(id -u)}" -eq 0 ]; then
        "$@"
    elif command -v sudo >/dev/null 2>&1 && sudo -n true 2>/dev/null; then
        sudo "$@"
    elif has_gui && command -v pkexec >/dev/null 2>&1; then
        pkexec "$@"
    elif [ -t 0 ] && [ -t 1 ] && command -v sudo >/dev/null 2>&1; then
        sudo "$@"
    elif command -v pkexec >/dev/null 2>&1; then
        pkexec "$@"
    else
        err "Root privileges are required to run: $*"
        return 1
    fi
}

install_system_packages() {
    local pkg_mgr="$1"
    shift
    local pkgs=("$@")
    [ "${#pkgs[@]}" -gt 0 ] || return 0

    log "Installing system packages via $pkg_mgr: ${pkgs[*]}"

    case "$pkg_mgr" in
        dnf|dnf5)
            if ! run_privileged "$pkg_mgr" install -y "${pkgs[@]}" >> "$LOG_FILE" 2>&1; then
                # Handle Fedora ffmpeg vs ffmpeg-free (RPM Fusion vs stock Fedora repos)
                local fallback_pkgs=()
                local replaced=0
                local p
                for p in "${pkgs[@]}"; do
                    if [ "$p" = "ffmpeg" ]; then
                        fallback_pkgs+=("ffmpeg-free")
                        replaced=1
                    elif [ "$p" = "ffmpeg-free" ]; then
                        fallback_pkgs+=("ffmpeg")
                        replaced=1
                    else
                        fallback_pkgs+=("$p")
                    fi
                done
                if [ "$replaced" -eq 1 ]; then
                    warn "Retrying $pkg_mgr install with alternate ffmpeg package (${fallback_pkgs[*]})..."
                    run_privileged "$pkg_mgr" install -y "${fallback_pkgs[@]}" >> "$LOG_FILE" 2>&1
                else
                    return 1
                fi
            fi
            ;;
        apt)
            run_privileged apt-get update >> "$LOG_FILE" 2>&1
            run_privileged apt-get install -y "${pkgs[@]}" >> "$LOG_FILE" 2>&1
            ;;
        pacman)
            run_privileged pacman -Sy --noconfirm --needed "${pkgs[@]}" >> "$LOG_FILE" 2>&1
            ;;
        zypper)
            run_privileged zypper --non-interactive install "${pkgs[@]}" >> "$LOG_FILE" 2>&1
            ;;
        *)
            err "Unsupported package manager. Please install manually: ${pkgs[*]}"
            return 1
            ;;
    esac
}

ensure_zenity() {
    has_gui || return 1
    if command -v zenity >/dev/null 2>&1; then
        return 0
    fi

    local pkg_mgr
    pkg_mgr="$(detect_pkg_manager)"
    if [ -z "$pkg_mgr" ]; then
        return 1
    fi

    log "Zenity not found; installing zenity for GNOME setup dialogs..."
    notify_user "Sophie Setup" "Installing Zenity to display interactive setup dialogs..."
    install_system_packages "$pkg_mgr" zenity || return 1
    command -v zenity >/dev/null 2>&1
}

start_progress() {
    local initial_text="${1:-Checking Sophie installation...}"
    has_gui || return 0
    command -v zenity >/dev/null 2>&1 || return 0

    close_progress
    PROGRESS_FIFO="$(mktemp -u "${TMPDIR:-/tmp}/sophie-progress.XXXXXX")"
    mkfifo "$PROGRESS_FIFO"
    zenity --progress \
        --title="Sophie — Setting Up" \
        --width=460 \
        --percentage=0 \
        --auto-close \
        --no-cancel \
        --text="$initial_text" < "$PROGRESS_FIFO" >/dev/null 2>&1 &
    PROGRESS_PID=$!
    exec 3>"$PROGRESS_FIFO"
}

progress_update() {
    local pct="$1"
    local msg="$2"
    log "$msg"
    if [ -n "$PROGRESS_PID" ]; then
        printf '%s\n# %s\n' "$pct" "$msg" >&3 2>/dev/null || true
    fi
}

show_log_dialog() {
    local file="${1:-$LOG_FILE}"
    local title="${2:-Sophie — Log Details}"
    if has_gui && command -v zenity >/dev/null 2>&1; then
        zenity --text-info \
            --title="$title" \
            --width=760 \
            --height=500 \
            --filename="$file" >/dev/null 2>&1 || true
    else
        cat "$file" >&2
    fi
}

# Interactive error dialog with View Log / Retry (or custom action) / Close.
# Returns 0 if user clicked the primary retry/repair button, 1 if user chose Close.
show_interactive_error_dialog() {
    local title="$1"
    local message="$2"
    local retry_label="${3:-Retry}"
    local log_path="${4:-$LOG_FILE}"

    close_progress
    err "$title: $message"

    if ! has_gui || ! ensure_zenity; then
        printf '[Sophie] %s\n%s\n' "$title" "$message" >&2
        if [ -f "$log_path" ] && [ -s "$log_path" ]; then
            printf '[Sophie] --- Log output ---\n' >&2
            tail -n 30 "$log_path" >&2
        fi
        notify_user "$title" "$message" "critical"
        return 1
    fi

    while true; do
        local rc=0
        local choice=""
        choice="$(zenity --question \
            --title="$title" \
            --width=500 \
            --no-markup \
            --ok-label="$retry_label" \
            --cancel-label="Close" \
            --extra-button="View Log" \
            --text="$message" 2>/dev/null)" || rc=$?

        if [ "$choice" = "View Log" ]; then
            show_log_dialog "$log_path" "$title — Log"
            continue
        elif [ "$rc" -eq 0 ]; then
            return 0
        else
            return 1
        fi
    done
}

# Confirmation dialog before installing/fixing dependencies.
# Returns 0 if user wants to proceed, 1 if cancelled.
show_confirm_repair_dialog() {
    local summary="$1"
    if ! has_gui || ! ensure_zenity; then
        return 0
    fi

    local rc=0
    zenity --question \
        --title="Sophie — Installation Repair Needed" \
        --width=520 \
        --no-markup \
        --ok-label="Fix & Install" \
        --cancel-label="Cancel" \
        --text="$summary" >/dev/null 2>&1 || rc=$?
    return "$rc"
}

check_python_gi() {
    local py="$1"
    [ -n "$py" ] && [ -x "$py" ] || return 1
    "$py" -c "
import gi
gi.require_version('Gtk', '4.0')
gi.require_version('Gio', '2.0')
gi.require_version('Adw', '1')
from gi.repository import Gtk, Gio, GLib, Adw, Pango
" >/dev/null 2>&1
}

check_venv_layout() {
    [ -x "$VENV_PYTHON" ] || return 1
    "$VENV_PYTHON" -c "
import os, site, sys
assert sys.prefix != sys.base_prefix
prefix = os.path.realpath(sys.prefix)
assert any(
    os.path.isdir(p) and os.path.realpath(p).startswith(prefix)
    for p in site.getsitepackages()
)
" >/dev/null 2>&1
}

ensure_schema_compiled() {
    [ -f "$SCHEMA_FILE" ] || return 0
    command -v glib-compile-schemas >/dev/null 2>&1 || return 1

    local target_xml="$SCHEMA_DIR/${SCHEMA_ID}.gschema.xml"
    local compiled="$SCHEMA_DIR/gschemas.compiled"

    if [ ! -f "$compiled" ] || [ ! -f "$target_xml" ] || ! cmp -s "$SCHEMA_FILE" "$target_xml" || [ "$SCHEMA_FILE" -nt "$compiled" ]; then
        mkdir -p "$SCHEMA_DIR"
        cp "$SCHEMA_FILE" "$target_xml"
        glib-compile-schemas "$SCHEMA_DIR" >> "$LOG_FILE" 2>&1
    fi

    export GSETTINGS_SCHEMA_DIR="$SCHEMA_DIR${GSETTINGS_SCHEMA_DIR:+:$GSETTINGS_SCHEMA_DIR}"
}

check_full_environment() {
    # 1. Runtime CLI tools
    command -v xclip >/dev/null 2>&1 || return 1
    command -v mpv >/dev/null 2>&1 || return 1
    command -v ffmpeg >/dev/null 2>&1 || return 1

    # 2. Setup stamp vs requirements.txt freshness
    if [ ! -f "$STAMP_FILE" ]; then
        return 1
    fi
    if [ -f "$REQ_FILE" ] && [ "$REQ_FILE" -nt "$STAMP_FILE" ]; then
        return 1
    fi

    # 3. Ensure local GSettings schema is up to date (fast, no sudo)
    ensure_schema_compiled || return 1

    # 4. Single Python check for venv health, GI/GTK4/Adw imports, and GSettings schema
    [ -x "$VENV_PYTHON" ] || return 1
    "$VENV_PYTHON" -c "
import os, site, sys, gi
assert sys.prefix != sys.base_prefix
prefix = os.path.realpath(sys.prefix)
assert any(
    os.path.isdir(p) and os.path.realpath(p).startswith(prefix)
    for p in site.getsitepackages()
)
gi.require_version('Gtk', '4.0')
gi.require_version('Gio', '2.0')
gi.require_version('Adw', '1')
from gi.repository import Gtk, Gio, GLib, Adw, Pango
src = Gio.SettingsSchemaSource.get_default()
assert src is not None and src.lookup('$SCHEMA_ID', True) is not None
" >/dev/null 2>&1
}

get_extra_pip_requirements() {
    [ -f "$REQ_FILE" ] || return 0
    # Return any requirements other than pygobject (ignoring blank lines and comments)
    tr -d '\r' < "$REQ_FILE" \
        | grep -viE '^[[:space:]]*(#.*|pygobject([<>=!~[:space:]\[].*)?)?[[:space:]]*$' \
        || true
}

# Populates global diagnosis state before prompting or fixing
MISSING_PKGS=()
DIAG_BULLETS=()
NEED_VENV_REBUILD=0
LAST_ERROR_MSG=""

diagnose_installation() {
    MISSING_PKGS=()
    DIAG_BULLETS=()
    NEED_VENV_REBUILD=0
    LAST_ERROR_MSG=""

    local pkg_mgr
    pkg_mgr="$(detect_pkg_manager)"
    local sys_python
    sys_python="$(resolve_system_python)"

    if [ -z "$sys_python" ]; then
        case "$pkg_mgr" in
            dnf|dnf5|apt|zypper) MISSING_PKGS+=("python3") ;;
            pacman) MISSING_PKGS+=("python") ;;
            *) MISSING_PKGS+=("python3") ;;
        esac
        DIAG_BULLETS+=("• Python 3 is missing")
    fi

    if ! command -v glib-compile-schemas >/dev/null 2>&1; then
        case "$pkg_mgr" in
            dnf|dnf5|pacman) MISSING_PKGS+=("glib2") ;;
            apt) MISSING_PKGS+=("libglib2.0-bin") ;;
            zypper) MISSING_PKGS+=("glib2-tools") ;;
            *) MISSING_PKGS+=("glib-compile-schemas") ;;
        esac
        DIAG_BULLETS+=("• GLib schema compiler (glib-compile-schemas) is missing")
    fi

    local missing_tools=()
    if ! command -v xclip >/dev/null 2>&1; then
        MISSING_PKGS+=("xclip")
        missing_tools+=("xclip")
    fi
    if ! command -v mpv >/dev/null 2>&1; then
        MISSING_PKGS+=("mpv")
        missing_tools+=("mpv")
    fi
    if ! command -v ffmpeg >/dev/null 2>&1; then
        if [ "$pkg_mgr" = "dnf" ] || [ "$pkg_mgr" = "dnf5" ]; then
            if "$pkg_mgr" -q -C list --available ffmpeg >/dev/null 2>&1; then
                MISSING_PKGS+=("ffmpeg")
            else
                MISSING_PKGS+=("ffmpeg-free")
            fi
        else
            MISSING_PKGS+=("ffmpeg")
        fi
        missing_tools+=("ffmpeg")
    fi
    if [ "${#missing_tools[@]}" -gt 0 ]; then
        DIAG_BULLETS+=("• Missing audio/clipboard tools: ${missing_tools[*]}")
    fi

    if has_gui && ! command -v zenity >/dev/null 2>&1; then
        MISSING_PKGS+=("zenity")
        DIAG_BULLETS+=("• Missing GNOME dialog helper: zenity")
    fi

    if [ -z "$sys_python" ] || ! check_python_gi "$sys_python"; then
        case "$pkg_mgr" in
            dnf|dnf5)
                MISSING_PKGS+=("python3-gobject" "python3-cairo" "gtk4" "libadwaita" "gobject-introspection")
                ;;
            apt)
                MISSING_PKGS+=("python3-gi" "python3-gi-cairo" "gir1.2-gtk-4.0" "gir1.2-adw-1")
                ;;
            pacman)
                MISSING_PKGS+=("python-gobject" "python-cairo" "gtk4" "libadwaita")
                ;;
            zypper)
                MISSING_PKGS+=("python3-gobject" "python3-pycairo" "typelib-1_0-Gtk-4_0" "typelib-1_0-Adw-1")
                ;;
            *)
                MISSING_PKGS+=("python3-gobject" "gtk4" "libadwaita")
                ;;
        esac
        DIAG_BULLETS+=("• Missing Python GTK4 / Libadwaita bindings (gi module)")
    fi

    if [ "$pkg_mgr" = "apt" ] && { [ -z "$sys_python" ] || ! "$sys_python" -m venv --help >/dev/null 2>&1; }; then
        MISSING_PKGS+=("python3-venv")
    fi

    if ! check_venv_layout; then
        NEED_VENV_REBUILD=1
        local py_label="current Python"
        if [ -n "$sys_python" ]; then
            py_label="$("$sys_python" --version 2>&1 || echo "current Python")"
        fi
        DIAG_BULLETS+=("• Python virtual environment needs to be created/rebuilt for $py_label")
    elif ! check_python_gi "$VENV_PYTHON" && ! grep -q '^include-system-site-packages = true' "$VENV_DIR/pyvenv.cfg" 2>/dev/null; then
        NEED_VENV_REBUILD=1
        DIAG_BULLETS+=("• Python virtual environment needs to be rebuilt with system GTK bindings")
    fi

    if [ -f "$SCHEMA_FILE" ]; then
        local target_xml="$SCHEMA_DIR/${SCHEMA_ID}.gschema.xml"
        local compiled="$SCHEMA_DIR/gschemas.compiled"
        if [ ! -f "$compiled" ] || [ ! -f "$target_xml" ] || ! cmp -s "$SCHEMA_FILE" "$target_xml" || [ "$SCHEMA_FILE" -nt "$compiled" ]; then
            DIAG_BULLETS+=("• GSettings schema ($SCHEMA_ID) needs to be compiled")
        fi
    fi

    if [ "${#DIAG_BULLETS[@]}" -eq 0 ]; then
        DIAG_BULLETS+=("• Installation stamp or Python requirements need to be verified")
    fi
}

perform_repair_once() {
    LAST_ERROR_MSG=""
    : > "$LOG_FILE"
    log "Starting Sophie installation check in $APP_DIR"

    # Make sure Zenity is available first if running in a GUI session
    ensure_zenity || true

    diagnose_installation

    local pkg_mgr
    pkg_mgr="$(detect_pkg_manager)"

    # Early, crystal-clear error if packages are missing and we're inside a Flatpak sandbox or unsupported env
    if [ "${#MISSING_PKGS[@]}" -gt 0 ] && [ -z "$pkg_mgr" ]; then
        if is_flatpak_sandbox; then
            LAST_ERROR_MSG="Sophie was launched inside a Flatpak sandbox (for example, Flatpak VS Code's integrated terminal), where your host Fedora system tools (dnf, xclip, mpv, GTK/Python) are isolated and unavailable.

Missing inside sandbox: ${MISSING_PKGS[*]}

Please run this script from your normal Fedora terminal or GNOME keyboard shortcut:
$APP_DIR/sophie.sh"
        elif command -v rpm-ostree >/dev/null 2>&1; then
            LAST_ERROR_MSG="Detected Fedora Atomic / Silverblue (rpm-ostree), which cannot install layered packages without a reboot.

Missing packages: ${MISSING_PKGS[*]}

Run this command in a terminal and reboot:
rpm-ostree install ${MISSING_PKGS[*]}"
        else
            LAST_ERROR_MSG="Missing system dependencies (${MISSING_PKGS[*]}), and no supported package manager (dnf, dnf5, apt-get, pacman, zypper) was found.

Please install those packages using your distribution's package manager, then click Retry."
        fi
        err "$LAST_ERROR_MSG"
        return 1
    fi

    # Ask the user before making changes when in GUI mode
    local summary="Sophie detected missing or outdated components:

"
    local item
    for item in "${DIAG_BULLETS[@]}"; do
        summary+="${item}
"
    done
    if [ "${#MISSING_PKGS[@]}" -gt 0 ]; then
        summary+="
Packages to install via ${pkg_mgr}:
${MISSING_PKGS[*]}

Would you like Sophie to install and fix these automatically?
(You may be asked for your administrator password.)"
    else
        summary+="
Would you like Sophie to repair the local setup automatically?"
    fi

    if ! show_confirm_repair_dialog "$summary"; then
        log "User cancelled installation repair."
        exit 0
    fi

    start_progress "Preparing Sophie repair..."

    # --- 1. Install missing system packages ---
    if [ "${#MISSING_PKGS[@]}" -gt 0 ]; then
        progress_update 15 "Installing missing system packages (${MISSING_PKGS[*]})..."
        if ! install_system_packages "$pkg_mgr" "${MISSING_PKGS[@]}"; then
            LAST_ERROR_MSG="Failed to install required system packages via $pkg_mgr:
${MISSING_PKGS[*]}

Click 'View Log' to inspect the package manager output, or click 'Retry' to try again."
            return 1
        fi
    fi

    local sys_python
    sys_python="$(resolve_system_python)"
    if [ -z "$sys_python" ]; then
        LAST_ERROR_MSG="Python 3 is still not available after package installation."
        return 1
    fi

    # --- 2. Create or recreate the virtual environment ---
    if [ "$NEED_VENV_REBUILD" -eq 1 ] || ! check_venv_layout; then
        progress_update 45 "Creating virtual environment using $("$sys_python" --version 2>&1)..."
        rm -rf "$VENV_DIR"
        if ! "$sys_python" -m venv --system-site-packages "$VENV_DIR" >> "$LOG_FILE" 2>&1; then
            warn "Standard venv creation failed; retrying with --without-pip..."
            if ! "$sys_python" -m venv --system-site-packages --without-pip "$VENV_DIR" >> "$LOG_FILE" 2>&1; then
                LAST_ERROR_MSG="Failed to create the Python virtual environment in $VENV_DIR.

Click 'View Log' for details."
                return 1
            fi
        fi
    fi

    # --- 3. Install Python dependencies (prefer native system GI; fall back to pip build) ---
    if check_python_gi "$VENV_PYTHON"; then
        local extra_reqs
        extra_reqs="$(get_extra_pip_requirements)"
        if [ -n "$extra_reqs" ]; then
            progress_update 65 "Installing additional Python packages from requirements.txt..."
            local tmp_req
            tmp_req="$(mktemp)"
            printf '%s\n' "$extra_reqs" > "$tmp_req"
            if ! "$VENV_PYTHON" -m pip install -r "$tmp_req" >> "$LOG_FILE" 2>&1; then
                rm -f "$tmp_req"
                LAST_ERROR_MSG="Failed to install Python dependencies from requirements.txt.

Click 'View Log' for details."
                return 1
            fi
            rm -f "$tmp_req"
        fi
    else
        progress_update 60 "Installing build tools and PyGObject via pip..."
        warn "System PyGObject not available in $VENV_PYTHON; falling back to pip build..."
        local build_pkgs=()
        case "$pkg_mgr" in
            dnf|dnf5)
                build_pkgs=("gcc" "cairo-devel" "pkg-config" "gobject-introspection-devel" "gtk4-devel" "libadwaita-devel" "python3-devel" "glib2-devel")
                ;;
            apt)
                build_pkgs=("build-essential" "libcairo2-dev" "pkg-config" "libgirepository-2.0-dev" "libgtk-4-dev" "libadwaita-1-dev" "python3-dev" "python3-pip")
                ;;
            pacman)
                build_pkgs=("base-devel" "cairo" "pkgconf" "gobject-introspection" "gtk4" "libadwaita" "python-pip")
                ;;
            zypper)
                build_pkgs=("gcc" "cairo-devel" "pkg-config" "gobject-introspection-devel" "gtk4-devel" "libadwaita-devel" "python3-devel" "glib2-devel")
                ;;
        esac

        if [ "${#build_pkgs[@]}" -gt 0 ] && [ -n "$pkg_mgr" ]; then
            if ! install_system_packages "$pkg_mgr" "${build_pkgs[@]}"; then
                LAST_ERROR_MSG="Failed to install build dependencies for PyGObject: ${build_pkgs[*]}

Click 'View Log' for details."
                return 1
            fi
        fi

        "$VENV_PYTHON" -m pip install --upgrade pip >> "$LOG_FILE" 2>&1 || true
        if [ -f "$REQ_FILE" ]; then
            if ! "$VENV_PYTHON" -m pip install -r "$REQ_FILE" >> "$LOG_FILE" 2>&1; then
                LAST_ERROR_MSG="Failed to build/install PyGObject from requirements.txt via pip.

Click 'View Log' for details."
                return 1
            fi
        else
            if ! "$VENV_PYTHON" -m pip install pygobject >> "$LOG_FILE" 2>&1; then
                LAST_ERROR_MSG="Failed to build/install pygobject via pip.

Click 'View Log' for details."
                return 1
            fi
        fi
    fi

    # --- 4. Compile GSettings schema locally (no sudo needed) ---
    progress_update 80 "Compiling GSettings schema..."
    if ! ensure_schema_compiled; then
        LAST_ERROR_MSG="Failed to compile GSettings schema ($SCHEMA_FILE).

Click 'View Log' for details."
        return 1
    fi

    # --- 5. Final verification ---
    progress_update 92 "Verifying Sophie environment..."
    local verify_err=""
    if ! verify_err="$("$VENV_PYTHON" -c "
import os, site, sys, gi
assert sys.prefix != sys.base_prefix, 'Virtual environment not active'
prefix = os.path.realpath(sys.prefix)
assert any(
    os.path.isdir(p) and os.path.realpath(p).startswith(prefix)
    for p in site.getsitepackages()
), 'Virtual environment site-packages missing'
gi.require_version('Gtk', '4.0')
gi.require_version('Gio', '2.0')
gi.require_version('Adw', '1')
from gi.repository import Gtk, Gio, GLib, Adw, Pango
src = Gio.SettingsSchemaSource.get_default()
assert src is not None and src.lookup('$SCHEMA_ID', True) is not None, 'GSettings schema $SCHEMA_ID not found'
" 2>&1)"; then
        printf '%s\n' "$verify_err" >> "$LOG_FILE"
        LAST_ERROR_MSG="Python/GTK4 verification failed after setup:

$verify_err

Click 'View Log' for full setup details."
        return 1
    fi

    local tool
    for tool in xclip mpv ffmpeg; do
        if ! command -v "$tool" >/dev/null 2>&1; then
            LAST_ERROR_MSG="Required runtime tool '$tool' is still missing from PATH after setup."
            return 1
        fi
    done

    "$VENV_PYTHON" --version > "$STAMP_FILE" 2>&1
    progress_update 100 "Sophie is ready!"
    close_progress
    return 0
}

repair_with_ui_loop() {
    while true; do
        if perform_repair_once; then
            return 0
        fi
        if ! show_interactive_error_dialog "Sophie — Setup Error" "${LAST_ERROR_MSG:-Setup failed unexpectedly.}" "Retry" "$LOG_FILE"; then
            return 1
        fi
    done
}

# Fast path: if everything is healthy, launch immediately with minimal overhead
if ! check_full_environment; then
    if ! repair_with_ui_loop; then
        exit 1
    fi
fi

if [ "$CHECK_ONLY" -eq 1 ]; then
    exit 0
fi

# Ensure Python resolves the local 'sophie' package cleanly
export PYTHONPATH="$APP_DIR${PYTHONPATH:+:$PYTHONPATH}"

# Launch Sophie and catch any unexpected startup/runtime crashes in a GNOME dialog
while true; do
    [ -n "$RUN_LOG" ] && rm -f "$RUN_LOG" 2>/dev/null || true
    RUN_LOG="$(mktemp "${TMPDIR:-/tmp}/sophie-run.XXXXXX.log")"

    run_rc=0
    "$VENV_PYTHON" -m sophie "${APP_ARGS[@]}" 2>"$RUN_LOG" || run_rc=$?

    # Normal exit or intentional signal termination (SIGINT=130, SIGTERM=143)
    if [ "$run_rc" -eq 0 ] || [ "$run_rc" -eq 130 ] || [ "$run_rc" -eq 143 ]; then
        exit "$run_rc"
    fi

    # Unexpected error: show an interactive GNOME dialog so the user can view the log or repair setup
    snippet="$(tail -n 12 "$RUN_LOG" 2>/dev/null || true)"
    if [ -z "$snippet" ]; then
        snippet="Sophie exited unexpectedly with status code $run_rc."
    fi

    err_msg="Sophie encountered an error while starting (exit code $run_rc):

$snippet

You can inspect the full log or click 'Repair Setup' to re-check and fix dependencies."

    if show_interactive_error_dialog "Sophie — Launch Error" "$err_msg" "Repair Setup" "$RUN_LOG"; then
        rm -f "$STAMP_FILE"
        if ! repair_with_ui_loop; then
            exit 1
        fi
    else
        exit "$run_rc"
    fi
done
