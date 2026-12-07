#!/usr/bin/env python3
# This is the main entry point for the 'sophie' package.
# Running 'python3 -m sophie' will execute this file.

import sys
import os
import tempfile
from pathlib import Path

# Set environment variables
session = os.environ.get("XDG_SESSION_TYPE", "")
os.environ["MESA_NO_ERROR"] = "1"
os.environ["GSK_RENDERER"] = "opengl"
os.environ["GDK_BACKEND"] = "wayland" if session == "wayland" else "x11"
# ------------------

try:
    import gi
    gi.require_version('Adw', '1')
    from gi.repository import Adw     # type: ignore
    Adw.init() # Initialize libadwaita

    # --- KEY CHANGE ---
    # Use a relative import because we are now *inside* the package
    from .application import TTSPlayerApplication

except ImportError as e:
    print(f"Fatal Error: Could not import application modules.", file=sys.stderr)
    print(f"Error details: {e}", file=sys.stderr)
    sys.exit(1)


if __name__ == "__main__":
    app = None
    exit_status = 0

    try:
        app = TTSPlayerApplication()
        exit_status = app.run(sys.argv)
    except Exception as e:
        print(f"An unexpected error occurred: {e}", file=sys.stderr)
        exit_status = 1

    sys.exit(exit_status)