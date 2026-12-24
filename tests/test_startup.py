"""File locations, the tray icon, and starting the program"""

import os
import shutil
import socket
import subprocess
import sys
from unittest.mock import MagicMock

import pytest
from PIL import Image

import server
from conftest import (
    AUTH,
    ROOT,
    free_port,
    http,
    python_command,
    wait_until,
    write_config,
)


@pytest.fixture
def frozen(monkeypatch, tmp_path):
    """Pretend to be the packaged program, installed in tmp_path/app"""
    app = tmp_path / "app"
    app.mkdir()
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(app / "pc-remote"))
    monkeypatch.setattr(sys, "_MEIPASS", str(ROOT), raising=False)
    monkeypatch.setattr(server, "IS_MAC", False)
    return app


@pytest.fixture
def frozen_mac(frozen, monkeypatch, tmp_path):
    """Pretend to be the packaged Mac app; returns its config folder"""
    home = tmp_path / "home"
    monkeypatch.setattr(server, "IS_MAC", True)
    monkeypatch.setattr(
        os.path, "expanduser", lambda path: path.replace("~", str(home))
    )
    folder = home / "Library" / "Application Support" / "PC Remote"
    folder.mkdir(parents=True)
    return folder


# === File locations ===
def test_paths_from_source():
    assert server.get_base_path() == str(ROOT)
    assert os.path.isfile(os.path.join(server.get_icon_folder(), "icon.ico"))


def test_paths_when_packaged(frozen):
    assert server.get_base_path() == str(frozen)
    assert server.get_icon_folder() == os.path.join(str(ROOT), "static")


def test_mac_app_keeps_config_out_of_the_bundle(frozen_mac):
    assert os.path.normpath(server.get_base_path()) == str(frozen_mac)


def test_mac_first_run_creates_config_to_edit(frozen_mac, monkeypatch):
    for name in ("config", "auth_key", "allowed_commands"):
        monkeypatch.setattr(server, name, None)
    config = frozen_mac / "config.yaml"

    with pytest.raises(ValueError, match="auth_key"):
        server.initialize()
    assert config.read_text() == (ROOT / "config.example.mac.yaml").read_text()

    edited = config.read_text().replace("change-me", "mine")
    config.write_text(edited)
    server.initialize()
    assert server.auth_key == "mine"
    assert config.read_text() == edited, "must never overwrite the user's config"


def test_other_platforms_do_not_create_config(frozen):
    with pytest.raises(FileNotFoundError):
        server.load_server_config()
    assert not (frozen / "config.yaml").exists()


def test_output_goes_to_files_only_when_packaged(frozen, monkeypatch):
    before = sys.stdout, sys.stderr
    with monkeypatch.context() as m:
        m.setattr(sys, "frozen", False)
        server.redirect_output_to_files()
        assert (sys.stdout, sys.stderr) == before

    (frozen / "logs.txt").write_text("earlier\n")
    try:
        server.redirect_output_to_files()
        print("héllo")
        print("oops", file=sys.stderr)
        sys.stdout.close()
        sys.stderr.close()
    finally:
        sys.stdout, sys.stderr = before
    assert (frozen / "logs.txt").read_text(encoding="utf-8") == "earlier\nhéllo\n"
    assert (frozen / "errors.txt").read_text(encoding="utf-8") == "oops\n"


# === Tray icon ===
def test_tray_icon_and_menu(monkeypatch):
    pystray = MagicMock()
    monkeypatch.setitem(sys.modules, "pystray", pystray)
    open_folder, exit_now = MagicMock(), MagicMock()
    monkeypatch.setattr(server, "open_folder", open_folder)
    monkeypatch.setattr(os, "_exit", exit_now)

    server.run_tray()

    image = pystray.Icon.call_args.args[1]
    assert isinstance(image, Image.Image)
    pystray.Icon.return_value.run.assert_called_once_with()

    items = {call.args[0]: call.args[1] for call in pystray.MenuItem.call_args_list}
    assert list(items) == ["Open Config Folder", "Exit App"]
    icon = MagicMock()
    items["Open Config Folder"](icon, None)
    open_folder.assert_called_once_with(str(ROOT))
    exit_now.assert_not_called()
    items["Exit App"](icon, None)
    icon.stop.assert_called_once_with()
    exit_now.assert_called_once_with(0)


def test_startup_notification(monkeypatch):
    notify = MagicMock()
    monkeypatch.setattr(server, "notify", notify)
    server.notify_startup()
    assert notify.call_args.kwargs["message"] == "Server Started!"


# === Running "python server.py" for real ===
@pytest.fixture
def run_source(tmp_path):
    """Run a copy of the program, with stand-ins for the tray and notifications"""
    app = tmp_path / "source"
    app.mkdir()
    for name in ("server.py", "copy_to_clipboard.py", "os_support.py"):
        shutil.copy(ROOT / name, app)
    shutil.copytree(ROOT / "static", app / "static")
    (app / "plyer.py").write_text(
        "class notification:\n    notify = staticmethod(lambda **_: None)\n"
    )
    (app / "pystray.py").write_text(
        "import pathlib, time\n"
        "Menu = MenuItem = lambda *a: None\n"
        "class Icon:\n"
        "    def __init__(self, *a): pass\n"
        "    def run(self):\n"
        "        pathlib.Path('tray-started').touch()\n"
        "        time.sleep(60)\n"
    )
    processes = []

    def start():
        process = subprocess.Popen(
            [sys.executable, "server.py"],
            cwd=app,
            stdin=subprocess.PIPE,  # open but silent, like a terminal
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        processes.append(process)
        return process

    yield app, start
    for process in processes:
        process.kill()
        process.stdin.close()
        process.wait()


def test_program_starts_and_serves(run_source):
    app, start = run_source
    port = free_port()
    read_input = python_command("import sys; print(len(sys.stdin.read()))")
    commands = {"hello": {"command": "echo hello"}, "read": {"command": read_input}}
    write_config(app, commands, port=port)
    process = start()
    url = f"http://127.0.0.1:{port}"
    wait_until(lambda: http("GET", url), process=process)
    assert http("POST", f"{url}/run/hello")[0] == 401
    status, body = http("POST", f"{url}/run/hello", AUTH)
    assert status == 200 and '"output":"hello"' in body
    # A command that waits for input must get none, rather than hang
    status, body = http("POST", f"{url}/run/read", AUTH)
    assert status == 200 and '"output":"0"' in body

    tray_started = app / "tray-started"
    if sys.platform.startswith("linux"):
        assert not tray_started.exists(), "Game Mode has no tray"
    else:
        wait_until(tray_started.exists, process=process)
    assert process.poll() is None


@pytest.mark.parametrize("problem", ["unsafe key", "no config", "port in use"])
def test_program_reports_why_it_could_not_start(run_source, problem):
    app, start = run_source
    with socket.socket() as other_program:
        other_program.bind(("127.0.0.1", 0))
        other_program.listen()
        if problem != "no config":
            key = "change-me" if problem == "unsafe key" else "private"
            write_config(app, key=key, port=other_program.getsockname()[1])
        assert start().wait(timeout=30) != 0
    log = (app / "server_error.log").read_text(encoding="utf-8")
    expected = {
        "unsafe key": "Set server.auth_key",
        "no config": "config.yaml",
        "port in use": "could not start on port",
    }
    assert expected[problem] in log
