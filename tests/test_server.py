"""HTTP API and config handling"""

import sys
import threading
import time

import pytest
import yaml
from fastapi.testclient import TestClient
from pyperclip import PyperclipException

import server
from conftest import AUTH, KEY, python_command, write_config

PROTECTED = [("GET", "/clipboard"), ("POST", "/clipboard"), ("POST", "/run/hello")]


def test_root_needs_no_auth(client):
    response = client.get("/")
    assert response.status_code == 200
    assert response.json() == {"message": "Command server is running."}


# === Authentication ===
@pytest.mark.parametrize("method,path", PROTECTED)
@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"X-Auth-Key": ""},
        {"X-Auth-Key": "wrong"},
        {"X-Auth-Key": KEY.upper()},
        {"X-Auth-Key": KEY + "x"},
        {"X-Auth-Key": "clé".encode()},
        {"Authorization": KEY},
    ],
    ids=["none", "empty", "wrong", "case", "longer", "non-ascii", "wrong-header"],
)
def test_rejects_bad_auth(client, fake_clipboard, monkeypatch, method, path, headers):
    monkeypatch.setattr(
        server, "run_shell_command", lambda *_: pytest.fail("ran a command")
    )
    response = client.request(method, path, headers=headers, json={"text": "x"})
    assert response.status_code == 401
    fake_clipboard.write.assert_not_called()
    fake_clipboard.read.assert_not_called()


def test_every_route_except_root_requires_auth(client):
    public = {"/", "/docs", "/docs/oauth2-redirect", "/redoc", "/openapi.json"}
    paths = {route.path for route in server.app.routes} - public
    assert paths == {"/clipboard", "/run/{command_name}"}


def test_rejects_everything_when_no_key_is_loaded(client, monkeypatch):
    for unset in (None, ""):
        monkeypatch.setattr(server, "auth_key", unset)
        for headers in ({}, {"X-Auth-Key": ""}, AUTH):
            assert client.get("/clipboard", headers=headers).status_code == 401


@pytest.mark.parametrize(
    "key", [None, "", "   ", 12345, True, "change-me", "supersecretkey"]
)
def test_unsafe_keys_are_refused(key):
    with pytest.raises(ValueError, match="auth_key"):
        server.validate_auth_key(key)


def test_private_key_is_accepted():
    assert server.validate_auth_key("something private") == "something private"


@pytest.mark.parametrize("encoding", ["utf-8", "latin-1"])
def test_accented_key_works_however_the_client_encodes_it(monkeypatch, encoding):
    monkeypatch.setattr(server, "auth_key", "clé")
    # TestClient always sends UTF-8, so pass what the server would receive instead
    received = "clé".encode(encoding).decode("latin-1")
    assert server.is_authorized(received)
    assert not server.is_authorized(received + "x")


def test_spaces_around_the_key_are_ignored():
    # HTTP removes them from the header, so they would lock everyone out
    assert server.validate_auth_key(" private\n") == "private"
    with pytest.raises(ValueError, match="auth_key"):
        server.validate_auth_key(" change-me ")


@pytest.mark.parametrize("headers,reads_body", [({}, False), (AUTH, True)])
def test_body_is_not_read_without_the_key(client, headers, reads_body):
    read = []

    async def app(scope, receive, send):
        async def counting_receive():
            read.append(True)
            return await receive()

        await server.app(scope, counting_receive, send)

    response = TestClient(app).post("/clipboard", headers=headers, json={"text": "x"})
    assert response.status_code == (200 if reads_body else 401)
    assert bool(read) == reads_body


# === Clipboard ===
@pytest.mark.parametrize("text", ["hi", "", "héllo 🎮\nline two", "x" * 100_000])
def test_write_clipboard(client, fake_clipboard, text):
    response = client.post("/clipboard", headers=AUTH, json={"text": text})
    assert response.status_code == 200
    fake_clipboard.write.assert_called_once_with(text)


def test_write_clipboard_without_content_type(client, fake_clipboard):
    response = client.post("/clipboard", headers=AUTH, content='{"text": "hi"}')
    assert "content-type" not in response.request.headers
    assert response.status_code == 200
    fake_clipboard.write.assert_called_once_with("hi")


@pytest.mark.parametrize("body", [{}, {"text": None}, {"text": 5}, []])
def test_write_clipboard_rejects_bad_body(client, fake_clipboard, body):
    response = client.post("/clipboard", headers=AUTH, json=body)
    assert response.status_code == 422
    fake_clipboard.write.assert_not_called()


def test_read_clipboard(client, fake_clipboard):
    fake_clipboard.read.return_value = "héllo 🎮"
    response = client.get("/clipboard", headers=AUTH)
    assert response.status_code == 200
    assert response.json()["clipboard_contents"] == "héllo 🎮"


def test_clipboard_errors_are_reported(client, fake_clipboard):
    fake_clipboard.write.side_effect = PyperclipException("internal detail")
    fake_clipboard.read.side_effect = PyperclipException("internal detail")
    write = client.post("/clipboard", headers=AUTH, json={"text": "x"})
    read = client.get("/clipboard", headers=AUTH)
    assert (write.status_code, read.status_code) == (500, 500)
    assert write.json()["detail"] == "Could not write to the PC clipboard"
    assert read.json()["detail"] == "Could not read the PC clipboard"


# === Commands (these run real shell commands) ===
def test_runs_command(client):
    response = client.post("/run/hello", headers=AUTH)
    assert response.status_code == 200
    assert response.json() == {
        "status": "success",
        "message": "Executed hello",
        "output": "hello",
    }


def test_failing_command_returns_stderr(client):
    response = client.post("/run/fail", headers=AUTH)
    assert response.status_code == 500
    assert response.json()["detail"] == "Command failed: went wrong"


def test_undecodable_output_does_not_fail_the_request(client):
    # 0x81 is invalid in UTF-8 and in the usual Windows encoding, cp1252
    code = "import sys; sys.stdout.buffer.write(b'a' + bytes([0x81]) + b'b')"
    server.allowed_commands["binary"] = {"command": python_command(code)}
    response = client.post("/run/binary", headers=AUTH)
    assert response.status_code == 200
    output = response.json()["output"]
    assert output[0] == "a" and output[-1] == "b"


def test_timeout_kills_command_and_its_children(client, monkeypatch, tmp_path):
    ticks = tmp_path / "ticks"
    script = tmp_path / "child.py"
    script.write_text(
        "import time\n"
        "while True:\n"
        f"    open({str(ticks)!r}, 'a').write('x')\n"
        "    time.sleep(0.05)\n"
    )
    # The shell starts Python, so Python is a child of the process we launched
    server.allowed_commands["slow"] = {
        "command": f'"{sys.executable}" "{script}" && echo done'
    }
    monkeypatch.setattr(server, "COMMAND_TIMEOUT", 2)

    response = client.post("/run/slow", headers=AUTH)
    assert response.status_code == 504
    assert response.json()["detail"] == "slow timed out after 2 seconds"

    time.sleep(0.3)
    size = ticks.stat().st_size
    assert size > 0, "the child never started, so this proved nothing"
    time.sleep(0.5)
    assert ticks.stat().st_size == size, "the child is still running"


def test_slow_command_does_not_block_other_requests(client, tmp_path):
    release = tmp_path / "release"
    code = (
        "import os, time; "
        f"[time.sleep(0.05) for _ in range(200) if not os.path.exists({release.as_posix()!r})]"
    )
    server.allowed_commands["wait"] = {"command": python_command(code)}
    results = []
    with client:
        thread = threading.Thread(
            target=lambda: results.append(client.post("/run/wait", headers=AUTH))
        )
        thread.start()
        time.sleep(0.3)
        assert client.get("/").status_code == 200
        assert not results, "the slow command finished before the check"
        release.touch()
        thread.join(timeout=15)
    assert results[0].status_code == 200


def test_only_configured_commands_run(client):
    for name in ("missing", "echo hello", "hello;echo"):
        assert client.post(f"/run/{name}", headers=AUTH).status_code == 404


@pytest.mark.parametrize(
    "entry", [None, "echo hi", {"description": "x"}, {"command": 5}, {"command": " "}]
)
def test_command_without_command_text_is_explained(client, config_dir, entry):
    write_config(config_dir, {"broken": entry, "hello": {"command": "echo hello"}})
    server.initialize()
    response = client.post("/run/broken", headers=AUTH)
    assert response.status_code == 500
    assert "broken has no valid" in response.json()["detail"]
    assert client.post("/run/hello", headers=AUTH).status_code == 200

    # Correcting it works without a restart, like adding a command
    write_config(config_dir, {"broken": {"command": "echo fixed"}})
    assert client.post("/run/broken", headers=AUTH).json()["output"] == "fixed"


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has no process groups")
def test_timeout_when_a_detached_program_holds_the_output(client, monkeypatch):
    code = (
        "import subprocess, sys; "
        "subprocess.Popen(['sleep', '3'], start_new_session=True)"
    )
    server.allowed_commands["detached"] = {"command": python_command(code)}
    monkeypatch.setattr(server, "COMMAND_TIMEOUT", 1)
    assert client.post("/run/detached", headers=AUTH).status_code == 504


# === Config ===
def test_new_command_is_picked_up_without_restart(client, config_dir):
    assert client.post("/run/new", headers=AUTH).status_code == 404
    write_config(config_dir, {"new": {"command": "echo new"}})
    assert client.post("/run/new", headers=AUTH).json()["output"] == "new"


def test_reload_applies_a_changed_key(client, config_dir):
    write_config(config_dir, {"new": {"command": "echo new"}}, key="rotated")
    client.post("/run/new", headers=AUTH)  # triggers the reload
    assert client.get("/clipboard", headers=AUTH).status_code == 401
    rotated = {"X-Auth-Key": "rotated"}
    assert client.get("/clipboard", headers=rotated).status_code == 200


def test_bad_reload_keeps_the_working_config(client, config_dir):
    write_config(config_dir, {}, key="change-me")
    assert client.post("/run/missing", headers=AUTH).status_code == 500
    assert server.auth_key == KEY
    assert client.post("/run/hello", headers=AUTH).status_code == 200


@pytest.mark.parametrize(
    "content",
    [
        "server: [unclosed",
        "",
        "server:\ncommands: {}",
        'server: {auth_key: "rotated"}',
        'server: {auth_key: "rotated"}\ncommands: [hello]',
        None,
    ],
    ids=["bad yaml", "empty", "no server", "no commands", "list", "deleted"],
)
def test_broken_config_is_explained_and_changes_nothing(
    client, config_dir, caplog, content
):
    path = config_dir / "config.yaml"
    path.unlink() if content is None else path.write_text(content)
    response = client.post("/run/missing", headers=AUTH)
    assert response.status_code == 500
    assert "config.yaml could not be reloaded" in response.json()["detail"]
    assert "Could not reload config.yaml" in caplog.text
    assert server.auth_key == KEY
    assert client.post("/run/hello", headers=AUTH).status_code == 200


def test_blank_commands_section_means_no_commands(client, config_dir):
    path = config_dir / "config.yaml"
    path.write_text(f"server: {{auth_key: {KEY}}}\ncommands:\n")
    server.initialize()
    assert client.post("/run/hello", headers=AUTH).status_code == 404


@pytest.mark.parametrize("name", ["off", "on", "yes", "no", "1", "007", "null"])
def test_command_names_need_no_quotes(client, config_dir, name):
    (config_dir / "config.yaml").write_text(
        f"server: {{auth_key: {KEY}}}\ncommands:\n  {name}: {{command: echo ran}}\n"
    )
    assert client.post(f"/run/{name}", headers=AUTH).json()["output"] == "ran"


def test_config_can_share_settings_between_commands(client, config_dir):
    (config_dir / "config.yaml").write_text(
        f"server: {{auth_key: {KEY}}}\ncommands:\n"
        "  a: &a {command: echo ran}\n  b: {<<: *a, description: same}\n"
    )
    assert client.post("/run/b", headers=AUTH).json()["output"] == "ran"


def test_missing_config_is_an_error(config_dir):
    with pytest.raises(FileNotFoundError):
        server.initialize()


def test_invalid_yaml_is_an_error(config_dir):
    (config_dir / "config.yaml").write_text("server: [unclosed")
    with pytest.raises(yaml.YAMLError):
        server.initialize()


def test_config_is_read_as_utf8(config_dir):
    (config_dir / "config.yaml").write_text(
        'server: {auth_key: "clé 🎮"}\ncommands: {}\n', encoding="utf-8"
    )
    server.initialize()
    assert server.auth_key == "clé 🎮"
