# sophie/config.py
# This file now loads the user-configurable settings from GSettings.

import gi
gi.require_version('Gio', '2.0')
from gi.repository import Gio # type: ignore

# The schema ID we defined in our .xml file
SCHEMA_ID = "com.sophie.ttsplayer"

try:
    # This is the global settings object for the entire app
    settings = Gio.Settings.new(SCHEMA_ID)
except Exception as e:
    print(f"FATAL: Could not load GSettings schema '{SCHEMA_ID}'.")
    print("Did you compile the schema? (See README)")
    print(f"Error: {e}")
    # Fallback to a dummy object to avoid crashes
    settings = None