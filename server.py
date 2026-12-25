import logging
import os
import secrets
import shutil
import sys
from pydantic import BaseModel
import yaml
import threading
import time
import subprocess
from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse
import uvicorn
from pyperclip import PyperclipException
from copy_to_clipboard import copy_to_clipboard, retrieve_from_clipboard
from os_support import (
    COMMAND_POPEN_ARGS,
    IS_LINUX,
    IS_MAC,
    kill_process_tree,
    notify,
    open_folder,
    show_mac_error,
)

# Accept JSON without a Content-Type header, which some simple clients leave out.
# The strict check stops web pages posting to servers that need no key; ours does.
app = FastAPI(strict_content_type=False)

# Global vars initialized later
config = None
auth_key = None
allowed_commands = None

# Keys published in this repo, so never safe to run with
PUBLIC_AUTH_KEYS = {"supersecretkey", "change-me"}

COMMAND_TIMEOUT = 30  # seconds before a command is killed
STARTUP_TIMEOUT = 15  # seconds to wait for the server to start listening


def is_running_as_exe():
    """Detect if running from PyInstaller bundled executable"""
    return getattr(sys, "frozen", False)


def get_base_path():
    """Return the directory holding config.yaml and the logs"""
    if IS_MAC and is_running_as_exe():
        # Not next to the app: macOS may run a downloaded app from a random
        # read-only location, and files inside the bundle break its signature
        return os.path.expanduser("~/Library/Application Support/PC Remote")
    return os.path.dirname(
        sys.executable if is_running_as_exe() else os.path.abspath(__file__)
    )


def get_icon_folder():
    """Folder containing static assets like tray icons"""
    return (
        os.path.join(sys._MEIPASS, "static")
        if is_running_as_exe()
        else os.path.join(get_base_path(), "static")
    )


class ConfigLoader(yaml.SafeLoader):
    """Read names as text; YAML turns an unquoted off, yes or 1 into other types"""

    def construct_mapping(self, node, deep=False):
        self.flatten_mapping(node)  # expand any "<<" before it becomes plain text
        for key, _ in node.value:
            if isinstance(key, yaml.ScalarNode):
                key.tag = "tag:yaml.org,2002:str"
        return super().construct_mapping(node, deep)


def load_server_config():
    """Load YAML config from disk"""
    config_path = os.path.join(get_base_path(), "config.yaml")
    if IS_MAC and is_running_as_exe() and not os.path.exists(config_path):
        # First run: give the user a file to edit
        shutil.copyfile(
            os.path.join(sys._MEIPASS, "config.example.mac.yaml"), config_path
        )
    with open(config_path, "r", encoding="utf-8") as f:
        return yaml.load(f, Loader=ConfigLoader)


def validate_auth_key(key):
    """Reject keys that would leave the server effectively unprotected"""
    # HTTP drops spaces around a header, so a key with them could never match
    key = key.strip() if isinstance(key, str) else ""
    if not key or key in PUBLIC_AUTH_KEYS:
        raise ValueError(
            "Set server.auth_key in config.yaml to a private, quoted string "
            "(it is currently blank, not a string, or a published default)."
        )
    return key


def initialize():
    """Initialize global state from config"""
    global config, auth_key, allowed_commands
    new_config = load_server_config()
    if not isinstance(new_config, dict) or not isinstance(
        new_config.get("server"), dict
    ):
        raise ValueError("config.yaml needs a server section with an auth_key.")
    new_key = validate_auth_key(new_config["server"].get("auth_key"))
    if "commands" not in new_config:
        raise ValueError("config.yaml needs a commands section.")
    new_commands = new_config["commands"]
    if new_commands is None:
        new_commands = {}  # "commands:" with nothing under it
    if not isinstance(new_commands, dict):
        raise ValueError("Each command in config.yaml needs a name, like the examples.")

    # Only once everything is valid, so a bad reload changes nothing
    config, auth_key, allowed_commands = new_config, new_key, new_commands


def is_authorized(sent_key: str | None) -> bool:
    if not auth_key or sent_key is None:
        return False
    # Headers arrive decoded as Latin-1. Some clients, such as curl, send UTF-8,
    # so also compare the original bytes.
    return any(
        secrets.compare_digest(sent, auth_key.encode())
        for sent in (sent_key.encode(), sent_key.encode("latin-1"))
    )


def require_auth(x_auth_key: str | None = Header(default=None)):
    """Reject requests without the configured X-Auth-Key header"""
    if not is_authorized(x_auth_key):
        raise HTTPException(status_code=401, detail="Unauthorized")


@app.middleware("http")
async def check_key_before_reading_body(request: Request, call_next):
    """Reject uploads early: FastAPI reads the whole body before require_auth runs,
    so without this anyone could use up the memory without knowing the key.
    """
    if request.method not in ("GET", "HEAD") and not is_authorized(
        request.headers.get("x-auth-key")
    ):
        return JSONResponse({"detail": "Unauthorized"}, status_code=401)
    return await call_next(request)


@app.get("/")
def root():
    return {"message": "Command server is running."}


class CopyRequest(BaseModel):
    text: str


@app.post("/clipboard", dependencies=[Depends(require_auth)])
def to_clipboard(request: CopyRequest):
    try:
        copy_to_clipboard(request.text)
    except PyperclipException as e:
        raise HTTPException(
            status_code=500, detail="Could not write to the PC clipboard"
        ) from e
    return {"status": "success", "message": "Copied to PC clipboard"}


@app.get("/clipboard", dependencies=[Depends(require_auth)])
def from_clipboard():
    try:
        clipboard_contents: str = retrieve_from_clipboard()
    except PyperclipException as e:
        raise HTTPException(
            status_code=500, detail="Could not read the PC clipboard"
        ) from e
    return {"status": "success", "clipboard_contents": clipboard_contents}


def find_command(command_name: str) -> str | None:
    """Return the shell command to run, or None if it is missing or unusable"""
    cmd_config = allowed_commands.get(command_name)
    command = cmd_config.get("command") if isinstance(cmd_config, dict) else None
    return command if isinstance(command, str) and command.strip() else None


def reload_config():
    """Load config.yaml again, keeping the current config if it has a mistake"""
    try:
        initialize()
    except (OSError, ValueError, yaml.YAMLError) as e:
        logging.getLogger("uvicorn.error").error("Could not reload config.yaml: %s", e)
        raise HTTPException(
            status_code=500,
            detail="Command not found, and config.yaml could not be reloaded. "
            "The reason is in the log on the PC.",
        ) from e


@app.post("/run/{command_name}", dependencies=[Depends(require_auth)])
def run_command(command_name: str):
    """Endpoint to execute allowed commands"""
    command = find_command(command_name)

    # If missing, reload config and retry
    if command is None:
        reload_config()
        command = find_command(command_name)
    if command is None:
        if command_name in allowed_commands:
            raise HTTPException(
                status_code=500,
                detail=f'{command_name} has no valid "command" text in config.yaml',
            )
        raise HTTPException(
            status_code=404, detail="Command not found even after reloading config."
        )

    return run_shell_command(command, command_name)


def run_shell_command(cmd: str, command_name: str):
    """Run shell command and capture output"""
    process = subprocess.Popen(
        cmd,
        shell=True,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        **COMMAND_POPEN_ARGS,
    )
    try:
        stdout, stderr = process.communicate(timeout=COMMAND_TIMEOUT)
    except subprocess.TimeoutExpired as e:
        kill_process_tree(process)
        raise HTTPException(
            status_code=504,
            detail=f"{command_name} timed out after {COMMAND_TIMEOUT} seconds",
        ) from e

    if process.returncode != 0:
        raise HTTPException(
            status_code=500, detail=f"Command failed: {stderr.strip()}"
        )
    return {
        "status": "success",
        "message": f"Executed {command_name}",
        "output": stdout.strip(),
    }


# === System tray integration ===
def open_config_folder():
    """Open config folder in the file manager"""
    open_folder(get_base_path())


def stop_app(icon_obj, _):
    """Stop tray icon and exit entire app"""
    icon_obj.stop()
    os._exit(0)  # immediate exit


def run_tray():
    """Start system tray icon"""
    # Not at the top of the file: on Linux this fails without a display
    from PIL import Image
    from pystray import Icon, Menu, MenuItem

    menu = Menu(
        MenuItem("Open Config Folder", lambda icon, _: open_config_folder()),
        MenuItem("Exit App", stop_app),
    )
    icon = Icon(
        "PC Remote",
        Image.open(os.path.join(get_icon_folder(), "icon.ico")),
        "PC Remote",
        menu,
    )
    icon.run()


# === FastAPI server in background ===
def redirect_output_to_files():
    """Send logs to files when packaged, since there is no console"""
    if is_running_as_exe():
        sys.stdout = open(
            os.path.join(get_base_path(), "logs.txt"), "a", encoding="utf-8"
        )
        sys.stderr = open(
            os.path.join(get_base_path(), "errors.txt"), "a", encoding="utf-8"
        )


def start_server():
    """Start FastAPI in a thread and return the thread once it accepts requests"""
    # Must come first: creating uvicorn.Config sets up logging to these streams
    redirect_output_to_files()

    host, port = config["server"]["host"], config["server"]["port"]
    server = uvicorn.Server(uvicorn.Config(app, host=host, port=port))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()

    deadline = time.monotonic() + STARTUP_TIMEOUT
    while not server.started:
        if not thread.is_alive() or time.monotonic() > deadline:
            raise RuntimeError(
                f"PC Remote could not start on port {port}. "
                "Another program, or another copy of PC Remote, may be using it."
            )
        time.sleep(0.1)
    return thread


def notify_startup():
    """Show system notification on startup"""
    notify(
        title="PC Remote",
        message="Server Started!",
        app_name="PC Remote",
        timeout=5,
    )


if __name__ == "__main__":
    try:
        os.makedirs(get_base_path(), exist_ok=True)
        initialize()
        server_thread = start_server()
        notify_startup()
        if IS_LINUX:
            # Runs as a background service: Game Mode has no tray
            server_thread.join()
        else:
            run_tray()
    except Exception as e:
        # A Mac app starts in "/", which is read-only, so use a full path
        error_log = os.path.join(get_base_path(), "server_error.log")
        with open(error_log, "a", encoding="utf-8") as f:
            f.write(f"{e}\n")
        if IS_MAC and is_running_as_exe():
            show_mac_error(
                "PC Remote could not start",
                f"{e}\n\nConfig and logs are in {get_base_path()}",
            )
            open_folder(get_base_path())
        raise
