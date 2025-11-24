# Sophie TTS Player

A simple GTK4 application to read selected text aloud using [Piper TTS](https://github.com/rhasspy/piper "null"). 
This app was built and tested on Fedora 43/Gnome 49.

## Why Sophie?

I created Sophie out of necessity. As a medical student and a doctor committed to continued education, I have to consume massive amounts of text daily.

However, I also have ADHD, which makes keeping pace with large blocks of text a constant struggle. I found that having the text read aloud while I follow along helps keep my eyes (and ears) on the line, improving my focus and retention. Sophie is the tool I built to be that helper—simple, unobtrusive, and effective.

This project was refactored from a single 1000-line script into a modular Python package for better maintainability and extensibility.

## Features

- **Select & Read**: Highlight text anywhere and press a hotkey (via your desktop environment) to have Sophie read it.    
- **Modern UI**: A clean, responsive GTK4/Adwaita window with a media player interface.    
- **Mini-Player Mode**: A floating, always-on-top mini-player for unobtrusive control while reading.    
- **Auto-Setup**: Automatically downloads and installs the Piper TTS binary and voice models if missing.    
- **Playback Controls**: Play/pause, seek, playback speed control, and text visibility toggle.   
- **Save Audio**: Save the generated speech as an MP3 file.    
- **Customizable**: Adjust voice speed, expressiveness, and noise parameters.    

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
│   ├── application.py     (Main App class, owns services & windows)
│   ├── config.py          (GSettings configuration handling)
│   ├── exceptions.py      (Custom error classes)
│   ├── generation.py      (Service: Runs Piper & FFMPEG)
│   ├── playback.py        (Service: Controls MPV via IPC)
│   ├── setup_manager.py   (Service: Checks deps & downloads Piper/Models)
│   ├── ui_about.py        (The "About" window)
│   ├── ui_controls.py     (Widget: Reusable playback controls)
│   ├── ui_miniplayer.py   (Window: Floating mini-player)
│   ├── ui_settings.py     (Window: Preferences dialog)
│   ├── ui_window.py       (Window: Main application window)
│   └── utils.py           (Helper functions for paths & downloads)
│
├── run_sophie.py          (Main executable to launch the app)
│
├── piper/                 (Sandboxed Piper binaries & models - ignored by Git)
├── venv/                  (Your Python venv - ignored by Git)
└── sophie.sh              (Your launcher script)
```

## How to Run

1. **Organize Files**: Ensure all files listed above are in their correct directories.    
2. **Install Dependencies (3 Steps)**:    
    **A. System Build Dependencies (Fedora/GNOME)** These are required to _build_ the PyGObject wrapper.
    
    ```
    sudo dnf install gcc cairo-devel pkg-config gobject-introspection-devel gtk4-devel python3-devel
    ```
    
    **B. System Runtime Dependencies** The app needs these tools to function.
    
    ```
    sudo dnf install xclip mpv ffmpeg
    ```
    
    **C. Python Dependencies** Create your virtual environment and install the Python packages.
    
    ```
    # Create and activate the venv
    python3 -m venv venv
    source venv/bin/activate
    
    # Install from the requirements file
    pip install -r requirements.txt
    ```
    
3. **Compile and Install GSettings Schema** This is crucial. The app will not start without the schema installed.
    
    ```
    # Navigate to the root Sophie/ directory
    cd /path/to/Sophie/
    
    # 1. Copy the schema file to the system directory
    sudo cp com.sophie.ttsplayer.gschema.xml /usr/share/glib-2.0/schemas/
    
    # 2. Compile the schemas
    sudo glib-compile-schemas /usr/share/glib-2.0/schemas/
    ```
    
4. **Run**: The first time you run the app, it will detect that Piper is missing and offer to download it automatically into the `Sophie/piper/` folder.
    
    ```
    # Make sure your venv is active!
    python3 run_sophie.py
    ```
    

## `sophie.sh` (Launcher Example)

You can use this script to launch the app from a keyboard shortcut (e.g., `Ctrl+Alt+X`).

```
#!/bin/bash

# Navigate to the application directory
cd /home/tiago/Projects/Sophie/

# Run the main Python script using the module method
# This automatically handles the python path
./venv/bin/python3 -m sophie
```

## Future Roadmap

We have exciting plans to make Sophie an even more powerful study companion:

- **AI Integration**: Integrate LLMs (Large Language Models) to summarize selected text before reading or to extract key topics.    
- **Smart Sectioning**: Automatically detect headers and sections in long texts to allow chapter-based navigation.    
- **Highlight Follow-Along**: (Experimental) Visual highlighting of the text being read in real-time.    
- **Multi-Language Support**: Easy UI for downloading and switching between different language models.    

## Contributing

Sophie is an open-source project, and contributions are welcome! Whether you are a developer, a designer, or just have a great idea, I'd love to hear from you.
- **Found a bug?** Please open an Issue on GitHub.    
- **Have a feature request?** Submit a suggestion in the Issues tab.    
- **Want to improve the code?** Fork the
