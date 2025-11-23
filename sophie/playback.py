# This module defines the PlaybackService.
# Its only job is to manage the MPV process, its IPC socket,
# and its listener thread. It reports status back to the UI
# via callbacks.

import os
import sys
import threading
import subprocess
import socket
import json
import time
import tempfile
from pathlib import Path

import gi  # type: ignore
from gi.repository import GLib  # type: ignore

# Local project imports
from . import utils
from .exceptions import MissingDependencyError

class PlaybackService:
    """Handles audio playback using MPV and its IPC socket."""

    def __init__(self, on_position_update, on_duration_update, on_playback_finished):
        # Callbacks
        self.on_position_update = on_position_update
        self.on_duration_update = on_duration_update
        self.on_playback_finished = on_playback_finished

        # State
        self.player_process = None
        self.is_paused = False
        self.current_speed = "1.0"
        self.current_mp3 = None

        # MPV Socket IPC
        self.mpv_socket_path = None
        self.mpv_socket_lock = threading.Lock()
        self.mpv_listen_thread = None
        self.stop_listen_event = threading.Event()
        
        # Dependencies
        self.mpv_path = utils.find_mpv()
    
    def play(self, mp3_path, speed):
        """Starts playing a new audio file."""
        if not self.mpv_path:
            raise MissingDependencyError("MPV executable not found.")
            
        if self.player_process:
            self.stop() # Stop any existing playback

        self.current_mp3 = mp3_path
        self.current_speed = speed
        self.is_paused = False

        try:
            self.mpv_socket_path = Path(tempfile.gettempdir()) / f"sophie-mpv-{os.getpid()}.sock"
            
            mpv_cmd = [
                self.mpv_path,
                "--no-video",
                # removed for correcting reset state:  "--idle", # Keep process alive after stop/finish
                f"--speed={self.current_speed}",
                f"--input-ipc-server={self.mpv_socket_path}",
                str(self.current_mp3)
            ]
            
            self.player_process = subprocess.Popen(mpv_cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            
            # Start listener thread
            self.stop_listen_event.clear()
            self.mpv_listen_thread = threading.Thread(target=self._mpv_listen_thread, daemon=True)
            self.mpv_listen_thread.start()
            
            # Start status checker
            GLib.timeout_add(500, self._check_playback_status)
            return True

        except Exception as e:
            print(f"FATAL ERROR: Failed to start mpv: {e}", file=sys.stderr)
            self.player_process = None
            self._cleanup_socket()
            raise MissingDependencyError(f"Failed to start mpv: {e}")

    def toggle_play_pause(self):
        """Toggles play/pause state. Returns new pause state."""
        if not self.player_process:
            if self.current_mp3:
                # Restart playback if process died
                self.play(self.current_mp3, self.current_speed)
            return self.is_paused

        self.is_paused = not self.is_paused
        self.send_mpv_command(["set_property", "pause", self.is_paused])
        return self.is_paused

    def stop(self, silent=False):
        """Stops playback entirely."""
        self.stop_listen_event.set() # Signal listener thread to stop
        
        if self.player_process:
            self.send_mpv_command(["quit"])
            try:
                self.player_process.terminate()
            except Exception:
                pass
            self.player_process = None

        self.is_paused = False
        self._cleanup_socket()
        
        if not silent:
            # Manually trigger callbacks to reset UI
            GLib.idle_add(self.on_position_update, 0.0)
            GLib.idle_add(self.on_duration_update, 0.0)
            
    def seek(self, amount_seconds, relative=True):
        """Seeks in the audio."""
        if not self.player_process:
            return
        
        mode = "relative" if relative else "absolute"
        self.send_mpv_command(["seek", amount_seconds, mode])
        
    def set_speed(self, speed):
        """Sets the playback speed."""
        self.current_speed = speed
        if not self.player_process:
            return
        
        try:
            speed_float = float(self.current_speed)
            self.send_mpv_command(["set_property", "speed", speed_float])
        except Exception as e:
            print(f"Error setting mpv speed: {e}", file=sys.stderr)

    def send_mpv_command(self, command_list):
        """Sends a JSON command to the running mpv socket."""
        if not self.mpv_socket_path or not self.player_process:
            return

        def _send_command_thread():
            with self.mpv_socket_lock:
                try:
                    client_socket = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                    client_socket.settimeout(0.5) # Don't block forever
                    client_socket.connect(str(self.mpv_socket_path))
                    
                    command_data = {"command": command_list}
                    client_socket.sendall(json.dumps(command_data).encode('utf-8') + b'\n')
                    client_socket.recv(1024) # Clear buffer
                    
                except (socket.error, FileNotFoundError) as e:
                    print(f"Could not send command to mpv socket: {e}", file=sys.stderr)
                except Exception as e:
                    print(f"Unexpected error sending mpv command: {e}", file=sys.stderr)
                finally:
                    if 'client_socket' in locals():
                        client_socket.close()

        threading.Thread(target=_send_command_thread, daemon=True).start()

    def _mpv_listen_thread(self):
        """A thread that connects to mpv's socket and listens for events."""
        retries = 10
        while retries > 0 and not self.stop_listen_event.is_set():
            if self.mpv_socket_path and self.mpv_socket_path.exists():
                break
            time.sleep(0.1)
            retries -= 1
        
        if not retries and not self.stop_listen_event.is_set():
            print("Error: mpv socket file not found.", file=sys.stderr)
            return
            
        listener_socket = None
        try:
            listener_socket = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            listener_socket.connect(str(self.mpv_socket_path))
            
            listener_socket.sendall(b'{"command": ["observe_property", 1, "time-pos"]}\n')
            listener_socket.sendall(b'{"command": ["observe_property", 2, "duration"]}\n')
            
            buffer = ""
            while not self.stop_listen_event.is_set():
                data = listener_socket.recv(1024).decode('utf-8')
                if not data:
                    break # Socket closed
                
                buffer += data
                while '\n' in buffer:
                    line, buffer = buffer.split('\n', 1)
                    try:
                        event = json.loads(line)
                        if event.get("event") == "property-change":
                            GLib.idle_add(self._handle_mpv_property_change, event)
                    except json.JSONDecodeError:
                        pass
        
        except (socket.error, FileNotFoundError) as e:
            if not self.stop_listen_event.is_set():
                print(f"mpv listener socket error: {e}", file=sys.stderr)
        except Exception as e:
            if not self.stop_listen_event.is_set():
                print(f"Unexpected mpv listener error: {e}", file=sys.stderr)
        finally:
            if listener_socket:
                listener_socket.close()
            print("mpv listener thread stopped.")

    def _handle_mpv_property_change(self, event):
        """Handles property changes from mpv, called by GLib.idle_add."""
        name = event.get("name")
        data = event.get("data")
        
        if name == "duration" and data is not None:
            self.on_duration_update(data)
        elif name == "time-pos" and data is not None:
            self.on_position_update(data)
        
        return False # Remove from GLib idle loop

    def _check_playback_status(self):
        """Polls the mpv process to see if it has finished."""
        if self.player_process and self.player_process.poll() is not None:
            # Process has ended
            self.player_process = None
            self.is_paused = False
            # self.current_mp3 = None # <-- 2. DO NOT clear this. Let the service remember the file.
            self._cleanup_socket()
            GLib.idle_add(self.on_playback_finished)
            return False # Stop polling
        
        if self.player_process:
            return True # Continue polling
        
        return False # Stop polling

    def _cleanup_socket(self):
        """Safely remove the mpv socket file."""
        self.stop_listen_event.set()
        if self.mpv_socket_path and self.mpv_socket_path.exists():
            try:
                # Try a final quit command to help close listener socket
                with self.mpv_socket_lock:
                    try:
                        client_socket = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                        client_socket.settimeout(0.1)
                        client_socket.connect(str(self.mpv_socket_path))
                        client_socket.sendall(b'{"command": ["quit"]}\n')
                        client_socket.close()
                    except (socket.error, FileNotFoundError):
                        pass
                        
                self.mpv_socket_path.unlink()
                print("Cleaned up mpv socket.")
            except Exception as e:
                print(f"Warning: Could not remove socket file: {e}", file=sys.stderr)
        self.mpv_socket_path = None