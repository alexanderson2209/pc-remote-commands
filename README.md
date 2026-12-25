# PC Remote

A small server that lets other devices on your network run commands on your computer, and read or change its clipboard. It works on Windows, Mac and Steam Deck.

You list the commands in a config file and give each one a name. Other devices can only run commands on that list, and they need your key to do it.

PC Remote doesn't come with a phone app. You control it with HTTP requests, for example from `curl`, a script or a phone automation app.

> [!WARNING]
> PC Remote uses plain HTTP, so your key is not encrypted on the network. Only use it on a network you trust, and don't open its port to the internet. See [Security](#security).

## Install

Download the file for your system from the [latest release](https://github.com/alexanderson2209/pc-remote-commands/releases/latest).

| System | File |
|---|---|
| Windows | `pc-remote.zip` |
| Mac (Apple Silicon) | `pc-remote-mac.zip` |
| Steam Deck | `pc-remote-steamdeck.tar.gz` |

On Windows and Mac you choose your own key, called `auth_key`. Make it long and random. This prints a good one:

```powershell
# Windows (PowerShell)
[guid]::NewGuid().ToString("N")
```

```bash
# Mac
openssl rand -hex 16
```

### Windows

1. Extract the zip.
2. Open `config.yaml` and replace `change-me` with your key.
3. Run `pc-remote.exe`. It appears in the system tray.

### Mac

1. Extract the zip and open the app. It isn't signed with an Apple developer certificate, so you need to allow it under **System Settings → Privacy & Security**.
2. The first time, it creates a config file, shows an error, and opens the config folder. This is expected.
3. Open `config.yaml` in that folder and replace `change-me` with your key.
4. Open the app again. It appears in the menu bar.

macOS asks for permission the first time the example `shutdown` or `restart` command runs, so try them once while you are at the Mac.

### Steam Deck

1. Switch to Desktop Mode and download the file.
2. Open a terminal in the download folder and run:

   ```bash
   tar -xzf pc-remote-steamdeck.tar.gz
   cd pc-remote-steamdeck
   ./install_steamdeck.sh
   ```

3. Save the auth key it prints.

It doesn't need `sudo`. PC Remote runs in the background and starts with the Steam Deck, in both Game Mode and Desktop Mode. The clipboard only works in Desktop Mode.

To update, run the installer from a newer release. It keeps your config. To remove PC Remote but keep your config, run `./install_steamdeck.sh --uninstall`.

## Check that it works

On the same computer, open <http://localhost:8000>. You should see:

```json
{"message":"Command server is running."}
```

From another device, use the computer's IP address instead of `localhost`. If that doesn't connect, check that the computer's firewall allows PC Remote.

## Config

The settings are in `config.yaml`:

| System | Folder with the config and logs |
|---|---|
| Windows | The folder with `pc-remote.exe` |
| Mac | `~/Library/Application Support/PC Remote` |
| Steam Deck | `~/.local/share/pc-remote` |
| From source | The project folder |

On Windows and Mac, **Open Config Folder** in the tray or menu bar icon takes you there.

```yaml
server:
  host: 0.0.0.0           # listen on every network; 127.0.0.1 means this computer only
  port: 8000
  auth_key: "change-me"   # replace this: the server refuses to start with it

commands:
  say_hello:
    description: "Print hello in the console"
    command: "echo Hello from server!"
  restart:
    description: "Restart the computer"
    command: "shutdown /r /t 0"   # Windows
```

`description` is a note for you. The server doesn't use it.

There is a full example for each system: [Windows](config.example.yaml), [Mac](config.example.mac.yaml) and [Steam Deck](config.example.steamdeck.yaml).

### How commands run

- They run in the system's shell, as the user who started PC Remote.
- They get no keyboard input.
- They are stopped after 30 seconds.
- On a Mac, the app doesn't see your shell's `PATH`. Use full paths for tools you installed yourself, such as `/opt/homebrew/bin/<tool>`.

On Mac and Steam Deck, use this form to start a program that should keep running:

```yaml
    command: "nohup /path/to/program >/dev/null 2>&1 &"
```

### When changes take effect

Restart PC Remote after you edit the config:

- **Windows and Mac:** choose **Exit App** in the tray or menu bar icon, then open PC Remote again.
- **Steam Deck:** run `systemctl --user restart pc-remote`. To only stop it, use `stop` instead of `restart`.

New commands also work without a restart. When you call a name the server doesn't know, it reads the config again, which applies everything except `host` and `port`.

Until one of those happens, the old settings stay active. **A command you removed can still be run, and an old key still works.**

## HTTP API

Send your key in the `X-Auth-Key` header. These examples are for a Mac or Linux shell. Set your own address and key first:

```bash
PC=http://192.168.1.50:8000
KEY=your-auth-key
```

| Request | Needs key | What it does |
|---|---|---|
| `GET /` | No | Shows that the server is running |
| `POST /run/<name>` | Yes | Runs a command from the config |
| `GET /clipboard` | Yes | Reads the clipboard |
| `POST /clipboard` | Yes | Replaces the clipboard |

The server also has interactive API docs at `/docs`.

### Run a command

```bash
curl -X POST -H "X-Auth-Key: $KEY" "$PC/run/say_hello"
```

```json
{"status":"success","message":"Executed say_hello","output":"Hello from server!"}
```

The response comes after the command finishes.

### Read the clipboard

```bash
curl -H "X-Auth-Key: $KEY" "$PC/clipboard"
```

```json
{"status":"success","clipboard_contents":"some text"}
```

### Replace the clipboard

```bash
curl -X POST -H "X-Auth-Key: $KEY" -H "Content-Type: application/json" \
  -d '{"text": "Hello from my phone"}' "$PC/clipboard"
```

```json
{"status":"success","message":"Copied to PC clipboard"}
```

The clipboard is text only. The computer shows a notification when its clipboard is read or replaced, with the length of the text but not the text itself.

### Errors

Errors return JSON with a `detail` field that explains the problem.

| Status | Meaning |
|---|---|
| 401 | The key is missing or wrong |
| 404 | No command has that name |
| 422 | The request body isn't valid, for example `text` is missing |
| 500 | The command failed, the clipboard isn't available, or the config has a mistake |
| 504 | The command took longer than 30 seconds |

## Security

Anyone who has your key and can reach the server can run every command in your config, and read or replace your clipboard. They can't send commands of their own.

- **Nothing is encrypted.** PC Remote uses HTTP, not HTTPS. Someone who can watch the network traffic can see your key, clipboard text and command output, and can then use the key themselves.
- **Use it only on a network you trust**, such as your home network. Don't forward its port on your router. To reach it from elsewhere, use a VPN such as WireGuard or Tailscale, which encrypts the traffic.
- **Be careful with laptops and the Steam Deck.** With `host: 0.0.0.0`, the server listens on every network you join, including public Wi-Fi. Stop it before you join one, or set `host` to your VPN address.
- **Use a long, random key.** The server doesn't limit wrong guesses. It refuses a blank key and the example keys published here, but it doesn't check whether your own key is strong.
- **Your key is stored as plain text** in `config.yaml`. Don't share that file. If the key leaks, change it and restart PC Remote.
- **Commands have your permissions.** Don't run PC Remote as an administrator, and only add commands you'd be happy for a key holder to run at any time.
- **A few pages need no key:** `/`, `/docs`, `/redoc` and `/openapi.json`. They show that PC Remote is running, but not your commands, key or clipboard.

## If something goes wrong

Look in the folder with your config:

| File | Contents |
|---|---|
| `server_error.log` | Why PC Remote couldn't start |
| `errors.txt` | Server messages, including why a changed config couldn't be loaded |
| `logs.txt` | Each request, with the sender's IP address |

When you run from source, the last two are printed in the terminal instead.

## Run from source

Use Python 3.13, the version the builds use. Some of the pinned packages don't have ready-made downloads for Python 3.14 and later.

```bash
git clone https://github.com/alexanderson2209/pc-remote-commands.git
cd pc-remote-commands
python3.13 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp config.example.mac.yaml config.yaml
```

On Windows, create and activate the environment with `py -3.13 -m venv .venv` and `.venv\Scripts\activate`, and copy `config.example.yaml` instead. On a Steam Deck, copy `config.example.steamdeck.yaml`.

Set your own `auth_key` in `config.yaml`, then start the server:

```bash
python server.py
```

Don't start it with `uvicorn server:app`. That skips loading the config, so every request that needs a key is rejected.

On Linux there is no tray icon, and the clipboard needs the KDE desktop, which the Steam Deck uses.

## Run the tests

```bash
pip install -r requirements.txt -r requirements-dev.txt
python -m pytest
```

The tests use a fake clipboard, so they don't change yours. The exception is a few that only run when the `CI` environment variable is set, as it is on GitHub.

Tests for another system, or for a built app, are skipped. To test a built app, set `PC_REMOTE_BUILD` to its path:

```bash
PC_REMOTE_BUILD=dist/pc-remote.app python -m pytest tests/test_packaged_app.py
```

## Build

Install the requirements first, then build on the system you are building for:

| System | Command | Result |
|---|---|---|
| Windows | `build.bat` | `dist\pc-remote.exe` and `dist\config.yaml` |
| Mac | `bash build_mac.sh` | `dist/pc-remote.app` |
| Steam Deck (on x86-64 Linux) | `bash build_steamdeck.sh` | `dist/pc-remote-steamdeck.tar.gz` |

> [!CAUTION]
> `build.bat` copies your own `config.yaml` into `dist` if you have one, including your key. Remove it before you share that folder.

GitHub Actions tests and builds all three on every push. Pushing a tag that starts with `v`, such as `v1.2.0`, also adds the builds to a GitHub release.
