import importlib.util
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import MagicMock

import pytest
import yaml
from fastapi.testclient import TestClient

import copy_to_clipboard
import server

ROOT = Path(__file__).resolve().parent.parent
KEY = "test-key"
AUTH = {"X-Auth-Key": KEY}


def python_command(code: str) -> str:
    """A shell command, valid in both cmd and sh, that runs Python code.

    The code must not contain double quotes.
    """
    return f'"{sys.executable}" -c "{code}"'


def write_config(folder: Path, commands=None, key=KEY, port=8000):
    """Write a config.yaml, listening on this machine only"""
    config = {
        "server": {"host": "127.0.0.1", "port": port, "auth_key": key},
        "commands": commands or {},
    }
    path = Path(folder) / "config.yaml"
    path.write_text(yaml.safe_dump(config), encoding="utf-8")
    return path


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def http(method: str, url: str, headers=None, timeout=10):
    """Make a real HTTP request and return (status, body)"""
    request = urllib.request.Request(url, method=method, headers=headers or {})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status, response.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()


def wait_until(check, timeout=30, process: subprocess.Popen | None = None):
    """Poll until check() is truthy, failing early if the process exits"""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            if result := check():
                return result
        except OSError:
            pass
        if process is not None and process.poll() is not None:
            pytest.fail(f"Process exited early with code {process.returncode}")
        time.sleep(0.1)
    pytest.fail(f"Timed out after {timeout} seconds")


@pytest.fixture
def config_dir(tmp_path, monkeypatch):
    """Point the server at a temporary config folder"""
    monkeypatch.setattr(server, "get_base_path", lambda: str(tmp_path))
    for name in ("config", "auth_key", "allowed_commands"):
        monkeypatch.setattr(server, name, None)
    return tmp_path


@pytest.fixture
def fake_clipboard(monkeypatch):
    """Replace the clipboard and notifications, so tests never touch yours"""
    fake = MagicMock()
    fake.read.return_value = ""
    monkeypatch.setattr(copy_to_clipboard, "write_clipboard", fake.write)
    monkeypatch.setattr(copy_to_clipboard, "read_clipboard", fake.read)
    monkeypatch.setattr(copy_to_clipboard, "notify", fake.notify)
    return fake


@pytest.fixture
def client(config_dir, fake_clipboard):
    write_config(
        config_dir,
        {
            "hello": {"command": "echo hello"},
            "fail": {
                "command": python_command(
                    "import sys; sys.stderr.write('went wrong'); sys.exit(3)"
                )
            },
        },
    )
    server.initialize()
    # Report unhandled errors as a 500, as the real server does
    return TestClient(server.app, raise_server_exceptions=False)


@pytest.fixture
def load_os_support(monkeypatch):
    """Load a separate copy of os_support as if running on another platform"""

    def load(platform: str, frozen=False):
        with monkeypatch.context() as m:
            m.setattr(sys, "platform", platform)
            m.setattr(sys, "frozen", frozen, raising=False)
            spec = importlib.util.spec_from_file_location(
                f"os_support_{platform}", ROOT / "os_support.py"
            )
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
        return module

    return load
