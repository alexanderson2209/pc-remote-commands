import threading

import pyperclip
from plyer import notification

# Requests run in parallel threads, but only one can hold the clipboard
_clipboard_lock = threading.Lock()


def _describe(text: str) -> str:
    """Describe text by length only, so notifications never reveal it"""
    return f"{len(text):,} character{'' if len(text) == 1 else 's'}"


def copy_to_clipboard(text: str):
    with _clipboard_lock:
        pyperclip.copy(text)

    notification.notify(
        title="Copied to Clipboard",
        message=f"{_describe(text)} copied.",
        app_name="Clipboard Utility",
        timeout=3,  # seconds
    )


def retrieve_from_clipboard() -> str:
    """Returns the current contents of the system clipboard and shows a notification."""
    with _clipboard_lock:
        content = pyperclip.paste() or ""

    notification.notify(
        title="Clipboard Retrieved",
        message=f"{_describe(content)} sent to a remote device.",
        app_name="Clipboard Utility",
        timeout=3,  # seconds
    )
    return content
