# This file defines custom exceptions for the application.
# This keeps them separate and easily importable.

class MissingDependencyError(Exception):
    """Exception raised when a required system tool (xclip, mpv, ffmpeg) is not found."""
    pass

class OperationCanceledError(Exception):
    """Exception raised when a generation task is cancelled by the user."""
    pass