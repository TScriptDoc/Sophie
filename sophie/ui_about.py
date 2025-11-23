# sophie/ui_about.py

import gi
gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')
from gi.repository import Gtk, Adw # type: ignore
from pathlib import Path

# Define project root to find LICENSE
APP_PROJECT_ROOT = Path(__file__).parent.parent 
LICENSE_PATH = APP_PROJECT_ROOT / "LICENSE"

def create_about_window(parent_window):
    """
    Creates and returns a new, configured Adw.AboutWindow.
    This is a function, not a class, because Adw.AboutWindow is a "final" type.
    """
    
    # Try to read license and get author name
    try:
        license_text = LICENSE_PATH.read_text()
        # Get the first line, "Copyright (c) 2024 Tiago Sampaio Silva"
        first_line = license_text.split('\n')[0]
        # Get the name part, "Tiago Sampaio Silva"
        author_name = first_line.split(') 2024 ')[-1].strip()
        copyright_str = f"© 2024 {author_name}"
        
    except Exception as e:
        print(f"Warning: Could not read LICENSE file: {e}")
        license_text = "The MIT License\n\nCopyright (c) 2024 Tiago Sampaio Silva..."
        author_name = "Tiago Sampaio Silva"
        copyright_str = f"© 2024 {author_name}"

    # Create an *instance* of Adw.AboutWindow
    about_win = Adw.AboutWindow(transient_for=parent_window)
    
    # Configure the instance
    about_win.set_application_name("Sophie")
    about_win.set_version("1.0.0")
    about_win.set_developer_name(author_name)
    about_win.set_copyright(copyright_str)
    about_win.set_license_type(Gtk.License.MIT_X11)
    about_win.set_license(license_text)
    about_win.set_application_icon("com.sophie.ttsplayer") # App ID
    
    # Add a link to the Piper TTS project
    about_win.add_link(
        "Powered by Piper TTS", 
        "https://github.com/rhasspy/piper"
    )
    
    return about_win