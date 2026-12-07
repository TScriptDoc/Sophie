# Sophie TTS Player

A simple GTK4 application to read selected text aloud using [Piper TTS](https://github.com/rhasspy/piper "null").

This project was refactored from a single 1000-line script into a modular Python package for better maintainability.

## Screenshots

| Main Player | Application Menu |
| :---: | :---: |
| ![Sophie Main Player](docs/screenshots/player.png) | ![Application Menu](docs/screenshots/menu.png) |

| Preferences — General & Voice | Preferences — Models Manager |
| :---: | :---: |
| ![General Preferences](docs/screenshots/preferences-general.png) | ![Models Manager](docs/screenshots/preferences-models.png) |

## Features

- **Select & Read**: Highlight text anywhere and press a hotkey (not included) to have Sophie read it.    
- **Modern UI**: A clean, responsive GTK4 window with a media player interface.   
- **Playback Controls**: Play/pause, seek, and playback speed control.    
- **Save Audio**: Save the generated speech as an MP3 file.    
- **Dependency Checks**: Helps you install missing system tools (`mpv`, `ffmpeg`, `xclip`).    

## Project Structure
The application is broken into the following components. This structure is ready for GitHub.

```
Sophie/
├── .gitignore             (Tells Git what to ignore)
├── LICENSE                (Your project's license)
├── README.md              (This file)
├── requirements.txt       (Python dependencies)
│
├── sophie/                (The main Python package)
│   ├── __init__.py        (Package marker)
│   ├── application.py     (TTSPlayerApplication class)
│   ├── config.py          (User-specific paths for Piper)
│   ├── exceptions.py      (Custom error classes)
│   ├── generation.py      (GenerationService for Piper/FFMPEG)
│   ├── playback.py        (PlaybackService for MPV/IPC)
│   ├── ui_window.py       (GtkPlayerWindow, the main UI)
│   └── utils.py           (Helper functions)
│
├── run_sophie.py          (Main executable to launch the app)
│
├── piper/                 (Your Piper data - ignored by Git)
├── venv/                  (Your Python venv - ignored by Git)
└── sophie.sh              (Your launcher script)
```

## How to Run


1. **Organize Files**: Follow the `instructions.txt` file to place all the new scripts in their correct directories.    
2. **Configure Paths**: Edit `sophie/config.py` to point to your `piper` executable and voice models.    
3. **Install Dependencies (3 Steps)**:    
    **A. System Build Dependencies (Fedora/GNOME)** These are required to _build_ the PyGObject wrapper. You must install these _before_ installing the Python requirements.
    
	```
	sudo dnf install gcc cairo-devel pkg-config gobject-introspection-devel gtk4-devel python3-devel
	```
    _(For Debian/Ubuntu, the package names would be different, e.g., `build-essential libcairo2-dev pkg-config libgirepository1.0-dev libgtk-4-dev`)_
    
    **B. System Runtime Dependencies** These are required to _run_ the app. The app will prompt you to install these if they are missing.
    
    - `xclip`        
    - `mpv`        
    - `ffmpeg` _(You can install them with: `sudo dnf install xclip mpv ffmpeg`)_        
    
    **C. Python Dependencies** Now, create your virtual environment and install the Python packages.
    
    ```
    # Create and activate the venv
    python3 -m venv venv
    source venv/bin/activate
    
    # Install from the requirements file
    pip install -r requirements.txt
    ```
    **D. Compile and Install GSettings Schema**

    This application uses GSettings to store user preferences. You must compile and install the schema file for the application to work.

    ```bash
    # Navigate to the root Sophie/ directory
    cd /path/to/Sophie/

    # 1. Copy the schema file to the system directory
    sudo cp com.sophie.ttsplayer.gschema.xml /usr/share/glib-2.0/schemas/

    # 2. Compile the schemas
    sudo glib-compile-schemas /usr/share/glib-2.0/schemas/
    ```
4. **Run**:
    
    ```
    # Make sure your venv is active!
    python3 run_sophie.py
    ```
    
## `sophie.sh` (Example)

You still need your `sophie.sh` script to grab the text and launch this app. It should now simply run the new executable:

```
#!/bin/bash

# This script is intended to be run by a system hotkey (e.g., Ctrl+Alt+X).
# It just needs to launch the main Python application.
# The application itself will grab the selected text.

# Navigate to the application directory
cd /home/tiago/bin/Sophie/

# Run the main Python script
# (Activate venv if you use one)
# source ./venv/bin/activate
python3 run_sophie.py
```