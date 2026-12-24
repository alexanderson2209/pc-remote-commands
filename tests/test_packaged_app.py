"""Runs the program built by PyInstaller.

Build it first, then set PC_REMOTE_BUILD to what was built:
dist/pc-remote.exe, dist/pc-remote.app or dist/pc-remote-steamdeck.tar.gz
"""

import os
import plistlib
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

import os_support
from conftest import AUTH, ROOT, free_port, http, wait_until, write_config

BUILD = os.environ.get("PC_REMOTE_BUILD")
pytestmark = pytest.mark.skipif(not BUILD, reason="PC_REMOTE_BUILD is not set")
mac_only = pytest.mark.skipif(sys.platform != "darwin", reason="Mac app only")


@pytest.fixture
def packaged(tmp_path):
    """Install a copy in tmp_path; returns its config folder and a start function"""
    build = (ROOT / BUILD).resolve()
    env = {**os.environ, "HOME": str(tmp_path)}
    if build.suffix == ".app":
        program = build / "Contents" / "MacOS" / "pc-remote"
        folder = tmp_path / "Library" / "Application Support" / "PC Remote"
    else:
        if build.suffix == ".gz":
            with tarfile.open(build) as tar:
                tar.extractall(tmp_path, filter="tar")
            program = tmp_path / "pc-remote-steamdeck" / "pc-remote" / "pc-remote"
        else:
            program = Path(shutil.copy(build, tmp_path))
        folder = program.parent
    processes = []

    def start():
        process = subprocess.Popen(
            [str(program)], cwd=tmp_path, env=env, **os_support.COMMAND_POPEN_ARGS
        )
        processes.append(process)
        return process

    yield folder, start
    for process in processes:
        os_support.kill_process_tree(process)
        process.wait(timeout=10)


def test_serves_requests(packaged):
    folder, start = packaged
    folder.mkdir(parents=True, exist_ok=True)
    port = free_port()
    show = "echo %PATH%" if sys.platform == "win32" else 'echo "[$LD_LIBRARY_PATH]"'
    commands = {"hello": {"command": "echo hello"}, "env": {"command": show}}
    write_config(folder, commands, port=port)
    process = start()
    url = f"http://127.0.0.1:{port}"
    wait_until(lambda: http("GET", url), timeout=60, process=process)

    assert http("POST", f"{url}/run/hello")[0] == 401
    status, body = http("POST", f"{url}/run/hello", AUTH)
    assert status == 200 and '"output":"hello"' in body
    if sys.platform.startswith("linux"):
        # Commands must not load the program's own bundled libraries
        assert "_internal" not in http("POST", f"{url}/run/env", AUTH)[1]

    wait_until(lambda: "Uvicorn running" in (folder / "errors.txt").read_text())
    # Long enough for a tray icon or notification that can't load to crash it
    with pytest.raises(subprocess.TimeoutExpired):
        process.wait(timeout=5)
    assert not (folder / "server_error.log").exists()
    assert http("GET", url)[0] == 200


@mac_only
def test_mac_first_run_creates_config(packaged):
    folder, start = packaged
    start()  # then waits on an error dialog, until the test ends it
    log = folder / "server_error.log"
    wait_until(lambda: "auth_key" in log.read_text(), timeout=60)
    example = (ROOT / "config.example.mac.yaml").read_text()
    assert (folder / "config.yaml").read_text() == example


@mac_only
def test_mac_app_metadata_and_signature():
    app = ROOT / BUILD
    info = plistlib.loads((app / "Contents" / "Info.plist").read_bytes())
    assert info["LSUIElement"] is True
    assert info["NSAppleEventsUsageDescription"]
    assert info["CFBundleIdentifier"] == "com.pc-remote-commands.pc-remote"
    subprocess.run(["codesign", "--verify", "--deep", "--strict", str(app)], check=True)
