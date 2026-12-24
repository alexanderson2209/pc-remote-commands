"""Example configs, build scripts and the GitHub workflow"""

import re
import shutil
import subprocess

import pytest
import yaml

import server
from conftest import ROOT

EXAMPLES = {
    "windows": "config.example.yaml",
    "mac": "config.example.mac.yaml",
    "steamdeck": "config.example.steamdeck.yaml",
}
SHELL_SCRIPTS = ["build_mac.sh", "build_steamdeck.sh", "install_steamdeck.sh"]


def read(name):
    return (ROOT / name).read_text(encoding="utf-8")


@pytest.fixture(params=EXAMPLES.values(), ids=EXAMPLES.keys())
def example(request):
    return yaml.safe_load(read(request.param))


# === Example configs ===
def test_example_config_is_complete(example):
    assert example["server"]["host"] == "0.0.0.0"
    assert example["server"]["port"] == 8000
    assert {"shutdown", "restart", "say_hello", "ls"} <= example["commands"].keys()
    for command in example["commands"].values():
        assert command["command"].strip() and command["description"].strip()


def test_example_key_is_never_accepted(example):
    with pytest.raises(ValueError):
        server.validate_auth_key(example["server"]["auth_key"])


@pytest.mark.parametrize(
    "platform,program",
    [("windows", "shutdown /"), ("mac", "osascript"), ("steamdeck", "systemctl")],
)
def test_example_power_commands_suit_the_platform(platform, program):
    commands = yaml.safe_load(read(EXAMPLES[platform]))["commands"]
    for name in ("shutdown", "restart"):
        assert commands[name]["command"].startswith(program)


# === Scripts ===
@pytest.mark.parametrize("name", SHELL_SCRIPTS)
def test_shell_script(name):
    script = read(name)
    assert script.startswith("#!/bin/bash\n")
    assert "set -euo pipefail" in script


@pytest.mark.skipif(not shutil.which("git"), reason="needs git")
@pytest.mark.skipif(not (ROOT / ".git").exists(), reason="needs the git repository")
@pytest.mark.parametrize("name", SHELL_SCRIPTS)
def test_shell_script_works_after_checkout(name):
    """bash rejects CRLF line endings, and ./script needs to be executable"""
    result = subprocess.run(
        ["git", "ls-files", "--stage", "--eol", name],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    assert result.stdout.startswith("100755 ")
    assert "i/lf" in result.stdout and "eol=lf" in result.stdout


def test_builds_include_the_files_the_program_needs():
    windows, mac = read("build.bat"), read("build_mac.sh")
    # Loaded by name at runtime, so PyInstaller can't find it on its own
    assert "--hidden-import=plyer.platforms.win.notification" in windows
    assert '--add-data "static;static"' in windows
    assert '--add-data "static:static"' in mac
    assert '--add-data "config.example.mac.yaml:."' in mac
    # A single file would unpack to /tmp, which SteamOS cleans while it runs
    assert re.search(r"^pyinstaller --onedir", read("build_steamdeck.sh"), re.M)


# === GitHub workflow ===
def test_workflow_builds_only_what_passed_the_tests():
    jobs = yaml.safe_load(read(".github/workflows/build.yml"))["jobs"]
    assert set(jobs) == {"test", "build", "build-steamdeck", "build-mac"}
    systems = " ".join(jobs["test"]["strategy"]["matrix"]["os"])
    assert all(system in systems for system in ("windows", "ubuntu", "macos"))
    assert jobs["build"]["needs"] == "test"
    # One at a time first, so jobs don't race to create the same release
    assert jobs["build-steamdeck"]["needs"] == jobs["build-mac"]["needs"] == "build"


@pytest.mark.parametrize("name", ["build", "build-steamdeck", "build-mac"])
def test_every_build_is_tested_before_upload(name):
    job = yaml.safe_load(read(".github/workflows/build.yml"))["jobs"][name]
    steps = job["steps"]
    tested = next(i for i, s in enumerate(steps) if "PC_REMOTE_BUILD" in s.get("env", {}))
    uploaded = next(
        i for i, s in enumerate(steps) if "upload-artifact" in s.get("uses", "")
    )
    assert tested < uploaded
