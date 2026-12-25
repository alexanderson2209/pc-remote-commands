"""Everything that differs between Windows, macOS and Linux (Steam Deck) lives here."""

import json
import os
import signal
import subprocess
import sys

import pyperclip

IS_WINDOWS = sys.platform == "win32"
IS_MAC = sys.platform == "darwin"
IS_LINUX = sys.platform.startswith("linux")

if IS_LINUX and getattr(sys, "frozen", False):
    # PyInstaller points this at its own bundled libraries, which can break the
    # system programs we launch, so put the original value back
    _original = os.environ.pop("LD_LIBRARY_PATH_ORIG", None)
    os.environ.pop("LD_LIBRARY_PATH", None)
    if _original is not None:
        os.environ["LD_LIBRARY_PATH"] = _original

# Extra Popen arguments for running configured commands
if IS_WINDOWS:
    # Without this, one undecodable byte of output fails the whole request
    COMMAND_POPEN_ARGS = {"errors": "replace"}
else:
    COMMAND_POPEN_ARGS = {
        # Own process group, so a timeout can kill the shell and its children
        "start_new_session": True,
        # Mac apps and systemd services may have no locale set, so don't rely on it
        "encoding": "utf-8",
        "errors": "replace",
    }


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

    if IS_LINUX:
        try:
            subprocess.run(
                ["notify-send", "-a", app_name, "-t", str(timeout * 1000)]
                + ["--", title, message],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=5,
            )
        except (OSError, subprocess.TimeoutExpired):
            pass  # expected in Game Mode, which has no notification service
        return

    from plyer import notification

    notification.notify(
        title=title, message=message, app_name=app_name, timeout=timeout
    )


def _klipper(method: str, *args: str) -> str | None:
    """Call KDE's clipboard manager, which only runs in Desktop Mode.

    SteamOS always has busctl, while pyperclip needs tools it may not include.
    """
    try:
        result = subprocess.run(
            ["busctl", "--user", "--json=short", "--timeout=5", "--", "call"]
            + ["org.kde.klipper", "/klipper", "org.kde.klipper.klipper", method]
            + (["s", *args] if args else []),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            encoding="utf-8",
            timeout=10,
        )
    except (OSError, subprocess.TimeoutExpired) as e:
        raise pyperclip.PyperclipException(f"Could not reach Klipper: {e}") from e
    if result.returncode != 0:
        raise pyperclip.PyperclipException(result.stderr.strip())
    return json.loads(result.stdout)["data"][0] if result.stdout.strip() else None


def write_clipboard(text: str):
    if IS_LINUX:
        _klipper("setClipboardContents", text)
    else:
        pyperclip.copy(text)


def read_clipboard() -> str:
    if IS_LINUX:
        return _klipper("getClipboardContents") or ""
    return pyperclip.paste() or ""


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
    if not IS_WINDOWS:
        try:
            # start_new_session makes the shell's pid the group id
            os.killpg(process.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            # Already exited. macOS says "not permitted" if the shell has exited but
            # a program it started in another group still holds its output open.
            pass
        return

    subprocess.run(
        ["taskkill", "/T", "/F", "/PID", str(process.pid)],
        capture_output=True,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
