"""Everything that differs between Windows and macOS lives here."""

import os
import signal
import subprocess
import sys

IS_MAC = sys.platform == "darwin"

# Extra Popen arguments for running configured commands
if IS_MAC:
    COMMAND_POPEN_ARGS = {
        # Own process group, so a timeout can kill the shell and its children
        "start_new_session": True,
        # Apps opened from Finder have no locale set, so don't rely on it
        "encoding": "utf-8",
        "errors": "replace",
    }
else:
    COMMAND_POPEN_ARGS = {}


def _osascript(script: str, *args: str, timeout: float | None = None):
    """Run AppleScript; args are passed separately so they can't inject code"""
    subprocess.run(
        ["osascript", "-e", f"on run argv\n{script}\nend run", *args],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        timeout=timeout,
    )


def notify(title: str, message: str, app_name: str, timeout: int):
    """Show a desktop notification"""
    if IS_MAC:
        # macOS picks the app name and how long the notification stays up
        try:
            _osascript(
                "display notification (item 2 of argv) with title (item 1 of argv)",
                title,
                message,
                timeout=5,
            )
        except (OSError, subprocess.TimeoutExpired):
            pass  # a missed notification must not fail the request
        return

    from plyer import notification

    notification.notify(
        title=title, message=message, app_name=app_name, timeout=timeout
    )


def show_mac_error(title: str, message: str):
    """Show an error dialog; a macOS app has no console to print to"""
    _osascript(
        "display alert (item 1 of argv) message (item 2 of argv) as critical",
        title,
        message,
    )


def open_folder(path: str):
    """Open a folder in Explorer or Finder"""
    if IS_MAC:
        subprocess.run(["open", path])
    else:
        os.startfile(path)


def kill_process_tree(process: subprocess.Popen):
    """Kill a shell and its children; killing only the shell leaves them running"""
    if IS_MAC:
        try:
            # start_new_session makes the shell's pid the group id
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass  # already exited
        return

    subprocess.run(
        ["taskkill", "/T", "/F", "/PID", str(process.pid)],
        capture_output=True,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
