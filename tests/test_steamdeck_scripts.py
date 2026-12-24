"""Runs the Steam Deck build and install scripts with stand-in system commands"""

import os
import re
import shutil
import subprocess
import sys
import tarfile

import pytest
import yaml

from conftest import ROOT

pytestmark = pytest.mark.skipif(
    not sys.platform.startswith("linux"), reason="Steam Deck scripts need Linux"
)

# Records each call, and acts like the service according to SERVICE
SYSTEMCTL = """#!/bin/bash
echo "$*" >> "$HOME/systemctl.log"
case "$*" in
    "--user restart "*)
        if [ "$SERVICE" = works ]; then
            echo "Uvicorn running" >> "$HOME/.local/share/pc-remote/errors.txt"
        fi ;;
    "--user is-active "*) [ "$SERVICE" = works ] ;;
esac
"""


def executable(path, content):
    path.write_text(content)
    path.chmod(0o755)


@pytest.fixture
def deck(tmp_path):
    """An extracted package, and an empty home folder"""
    (tmp_path / "bin").mkdir()
    executable(tmp_path / "bin" / "systemctl", SYSTEMCTL)
    executable(tmp_path / "bin" / "id", "#!/bin/bash\necho ${FAKE_UID:-1000}\n")

    package = tmp_path / "package"
    (package / "pc-remote" / "_internal").mkdir(parents=True)
    executable(package / "pc-remote" / "pc-remote", "version 1")
    (package / "pc-remote" / "_internal" / "old-library").touch()
    for name in ("install_steamdeck.sh", "config.example.steamdeck.yaml"):
        shutil.copy(ROOT / name, package)
    home = tmp_path / "home folder"
    home.mkdir()

    class Deck:
        app = home / ".local/share/pc-remote"
        config = app / "config.yaml"
        unit = home / ".config/systemd/user/pc-remote.service"
        calls = home / "systemctl.log"

        def install(self, *args, **env):
            return subprocess.run(
                ["bash", str(package / "install_steamdeck.sh"), *args],
                env={
                    "HOME": str(home),
                    "PATH": f"{tmp_path / 'bin'}:{os.environ['PATH']}",
                    "SERVICE": "works",
                    **env,
                },
                cwd="/",
                capture_output=True,
                text=True,
                timeout=30,
            )

    Deck.package = package
    return Deck()


def test_install(deck):
    result = deck.install()
    assert result.returncode == 0, result.stderr
    assert (deck.app / "pc-remote").read_text() == "version 1"
    assert os.access(deck.app / "pc-remote", os.X_OK)

    key = yaml.safe_load(deck.config.read_text())["server"]["auth_key"]
    assert re.fullmatch("[0-9a-f]{32}", key)
    assert f"Your auth key: {key}" in result.stdout
    assert deck.config.stat().st_mode & 0o777 == 0o600, "others could read the key"

    unit = deck.unit.read_text()
    assert "ExecStart=%h/.local/share/pc-remote/pc-remote\n" in unit
    assert "WantedBy=default.target" in unit
    assert "StartLimitBurst=" in unit
    calls = deck.calls.read_text().splitlines()
    order = ["daemon-reload", "enable pc-remote.service", "restart pc-remote.service"]
    positions = [calls.index(f"--user {call}") for call in order]
    assert positions == sorted(positions)
    assert all(call.startswith("--user ") for call in calls), "must not need sudo"


def test_every_install_gets_its_own_key(deck):
    deck.install()
    first = deck.config.read_text()
    deck.config.unlink()
    deck.install()
    assert deck.config.read_text() != first


def test_update_replaces_the_program_and_keeps_config(deck):
    deck.install()
    deck.config.write_text("my config")
    executable(deck.package / "pc-remote" / "pc-remote", "version 2")
    internal = deck.package / "pc-remote" / "_internal"
    (internal / "old-library").rename(internal / "new-library")

    result = deck.install()
    assert result.returncode == 0, result.stderr
    assert (deck.app / "pc-remote").read_text() == "version 2"
    assert os.listdir(deck.app / "_internal") == ["new-library"]
    assert deck.config.read_text() == "my config"
    assert "auth key" not in result.stdout


def test_failed_start_is_reported(deck):
    deck.install()  # leaves "Uvicorn running" in the log from this earlier start
    result = deck.install(SERVICE="broken")
    assert result.returncode == 1
    assert "did not start" in result.stderr
    assert "is running" not in result.stdout


def test_refuses_to_run_as_root(deck):
    result = deck.install(FAKE_UID="0")
    assert result.returncode == 1 and "sudo" in result.stderr
    assert not deck.app.exists()


def test_uninstall_keeps_config(deck):
    deck.install()
    result = deck.install("--uninstall")
    assert result.returncode == 0, result.stderr
    assert not deck.unit.exists()
    assert not (deck.app / "pc-remote").exists()
    assert not (deck.app / "_internal").exists()
    assert deck.config.exists()
    assert "--user disable --now pc-remote.service" in deck.calls.read_text()


def test_build_creates_an_installable_package(tmp_path):
    source, tools = tmp_path / "source", tmp_path / "bin"
    source.mkdir()
    tools.mkdir()
    for name in (
        "build_steamdeck.sh",
        "install_steamdeck.sh",
        "config.example.steamdeck.yaml",
    ):
        shutil.copy(ROOT / name, source)
    (source / "config.yaml").write_text("my private key")
    executable(
        tools / "pyinstaller",
        "#!/bin/bash\nmkdir -p dist/pc-remote/_internal\n"
        "echo program > dist/pc-remote/pc-remote\nchmod +x dist/pc-remote/pc-remote\n",
    )
    subprocess.run(
        ["bash", str(source / "build_steamdeck.sh")],
        env={"PATH": f"{tools}:{os.environ['PATH']}"},
        check=True,
        timeout=30,
    )
    with tarfile.open(source / "dist" / "pc-remote-steamdeck.tar.gz") as tar:
        members = {m.name: m for m in tar.getmembers() if m.isfile()}
    top = "pc-remote-steamdeck"
    assert set(members) == {
        f"{top}/pc-remote/pc-remote",
        f"{top}/install_steamdeck.sh",
        f"{top}/config.example.steamdeck.yaml",
    }, "the package must not include your own config.yaml"
    assert members[f"{top}/pc-remote/pc-remote"].mode & 0o111
    assert members[f"{top}/install_steamdeck.sh"].mode & 0o111
