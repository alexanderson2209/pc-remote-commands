"""Each platform's code, simulated so all of it is tested on any machine.

The real clipboard is only tested on GitHub, so running this never changes yours.
"""

import json
import os
import signal
import subprocess
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from pyperclip import PyperclipException

import os_support

on_ci = pytest.mark.skipif(
    not os.environ.get("CI"), reason="would overwrite your clipboard"
)


@pytest.fixture
def windows(load_os_support):
    return load_os_support("win32")


@pytest.fixture
def mac(load_os_support):
    return load_os_support("darwin")


@pytest.fixture
def linux(load_os_support):
    return load_os_support("linux")


@pytest.fixture
def run(monkeypatch):
    """Replace subprocess.run, so no real program is started"""
    fake = MagicMock(return_value=SimpleNamespace(returncode=0, stdout="", stderr=""))
    monkeypatch.setattr(subprocess, "run", fake)
    return fake


@pytest.mark.parametrize(
    "platform,flags",
    [
        ("win32", (True, False, False)),
        ("darwin", (False, True, False)),
        ("linux", (False, False, True)),
    ],
)
def test_platform_flags(load_os_support, platform, flags):
    module = load_os_support(platform)
    assert (module.IS_WINDOWS, module.IS_MAC, module.IS_LINUX) == flags


def test_command_arguments(windows, mac, linux):
    for module in (mac, linux):
        assert module.COMMAND_POPEN_ARGS["start_new_session"] is True
        assert module.COMMAND_POPEN_ARGS["encoding"] == "utf-8"
    assert "start_new_session" not in windows.COMMAND_POPEN_ARGS
    for module in (windows, mac, linux):
        assert module.COMMAND_POPEN_ARGS["errors"] == "replace"


# === LD_LIBRARY_PATH, which PyInstaller changes on Linux ===
@pytest.mark.parametrize(
    "platform,frozen,original,expected",
    [
        ("linux", True, "/user/libs", "/user/libs"),
        ("linux", True, None, None),
        ("linux", False, None, "/bundled"),
        ("darwin", True, None, "/bundled"),
    ],
)
def test_library_path_is_restored(
    load_os_support, monkeypatch, platform, frozen, original, expected
):
    monkeypatch.setenv("LD_LIBRARY_PATH", "/bundled")
    # Set first, so monkeypatch restores it even if os_support removes it
    monkeypatch.setenv("LD_LIBRARY_PATH_ORIG", original or "")
    if original is None:
        monkeypatch.delenv("LD_LIBRARY_PATH_ORIG")
    load_os_support(platform, frozen=frozen)
    assert os.environ.get("LD_LIBRARY_PATH") == expected


# === Notifications ===
TRICKY = '-- "quoted" & $(evil)'


def test_windows_notification(windows, monkeypatch):
    plyer = MagicMock()
    monkeypatch.setitem(sys.modules, "plyer", plyer)
    windows.notify("Title", "Message", "App", 3)
    plyer.notification.notify.assert_called_once_with(
        title="Title", message="Message", app_name="App", timeout=3
    )


def test_mac_notification(mac, run):
    mac.notify("Title", TRICKY, "App", 3)
    command = run.call_args.args[0]
    assert command[:2] == ["osascript", "-e"]
    assert "display notification" in command[2]
    assert "evil" not in command[2], "text must not become part of the script"
    assert command[3:] == ["Title", TRICKY]


def test_linux_notification(linux, run):
    linux.notify("Title", TRICKY, "App", 3)
    assert run.call_args.args[0] == [
        *["notify-send", "-a", "App", "-t", "3000"],
        *["--", "Title", TRICKY],
    ]


@pytest.mark.parametrize("platform", ["darwin", "linux"])
@pytest.mark.parametrize(
    "error", [FileNotFoundError(), subprocess.TimeoutExpired("x", 5)]
)
def test_failed_notification_is_ignored(load_os_support, run, platform, error):
    run.side_effect = error
    load_os_support(platform).notify("Title", "Message", "App", 3)
    assert run.call_args.kwargs["timeout"] == 5


def test_mac_error_dialog(mac, run):
    mac.show_mac_error("Title", TRICKY)
    command = run.call_args.args[0]
    assert "display alert" in command[2] and "evil" not in command[2]
    assert command[3:] == ["Title", TRICKY]


# === Clipboard ===
@pytest.mark.parametrize("platform", ["win32", "darwin"])
def test_pyperclip_clipboard(load_os_support, monkeypatch, platform):
    module = load_os_support(platform)
    fake = MagicMock()
    monkeypatch.setattr(module, "pyperclip", fake)
    module.write_clipboard("text")
    fake.copy.assert_called_once_with("text")
    fake.paste.return_value = "contents"
    assert module.read_clipboard() == "contents"
    fake.paste.return_value = None  # e.g. an image is on the clipboard
    assert module.read_clipboard() == ""


KLIPPER = ["org.kde.klipper", "/klipper", "org.kde.klipper.klipper"]


def test_linux_clipboard_write(linux, run):
    linux.write_clipboard(TRICKY)
    command = run.call_args.args[0]
    assert command[0] == "busctl" and "--user" in command
    # Everything after "--" is data, even if it looks like an option
    assert command[command.index("--") + 1 :] == [
        *["call", *KLIPPER, "setClipboardContents"],
        *["s", TRICKY],
    ]


@pytest.mark.parametrize("text", ["héllo 🎮\n", ""])
def test_linux_clipboard_read(linux, run, text):
    run.return_value.stdout = json.dumps({"type": "s", "data": [text]})
    assert linux.read_clipboard() == text
    assert run.call_args.args[0][-1] == "getClipboardContents"


@pytest.mark.parametrize(
    "error",
    [
        FileNotFoundError(),
        OSError("Argument list too long"),
        subprocess.TimeoutExpired("x", 10),
    ],
)
def test_linux_clipboard_unreachable(linux, run, error):
    run.side_effect = error
    with pytest.raises(PyperclipException):
        linux.read_clipboard()
    with pytest.raises(PyperclipException):
        linux.write_clipboard("x")


def test_linux_clipboard_in_game_mode(linux, run):
    run.return_value = SimpleNamespace(
        returncode=1, stdout="", stderr="The name is not activatable\n"
    )
    with pytest.raises(PyperclipException, match="not activatable"):
        linux.read_clipboard()


@on_ci
@pytest.mark.skipif(os_support.IS_LINUX, reason="needs a KDE desktop")
@pytest.mark.parametrize("text", ["plain", "héllo 🎮", "two\nlines"])
def test_real_clipboard(text):
    os_support.write_clipboard(text)
    assert os_support.read_clipboard().replace("\r\n", "\n") == text


# === Opening folders ===
def test_mac_open_folder(mac, run):
    mac.open_folder("/a folder")
    assert run.call_args.args[0] == ["open", "/a folder"]


def test_windows_open_folder(windows, monkeypatch):
    startfile = MagicMock()
    monkeypatch.setattr(os, "startfile", startfile, raising=False)
    windows.open_folder("C:\\a folder")
    startfile.assert_called_once_with("C:\\a folder")


# === Killing processes (test_server.py covers this with real processes) ===
@pytest.mark.parametrize("platform", ["darwin", "linux"])
def test_posix_kill(load_os_support, monkeypatch, platform):
    module = load_os_support(platform)
    killpg = MagicMock()
    monkeypatch.setattr(os, "killpg", killpg, raising=False)
    monkeypatch.setattr(signal, "SIGKILL", 9, raising=False)
    module.kill_process_tree(SimpleNamespace(pid=42))
    killpg.assert_called_once_with(42, 9)
    for already_exited in (ProcessLookupError, PermissionError):
        killpg.side_effect = already_exited
        module.kill_process_tree(SimpleNamespace(pid=42))


def test_windows_kill(windows, monkeypatch, run):
    monkeypatch.setattr(subprocess, "CREATE_NO_WINDOW", 0x08000000, raising=False)
    windows.kill_process_tree(SimpleNamespace(pid=42))
    assert run.call_args.args[0] == ["taskkill", "/T", "/F", "/PID", "42"]
    assert run.call_args.kwargs["creationflags"] == 0x08000000
