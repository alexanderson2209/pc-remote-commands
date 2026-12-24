#!/bin/bash
# Installs PC Remote on a Steam Deck, or updates it. No sudo needed.
# Everything goes in your home folder, so SteamOS updates don't remove it.
#
#   ./install_steamdeck.sh              install or update
#   ./install_steamdeck.sh --uninstall  remove it, keeping your config
set -euo pipefail
cd "$(dirname "$0")"

APP_DIR="$HOME/.local/share/pc-remote"
UNIT="$HOME/.config/systemd/user/pc-remote.service"
CONFIG="$APP_DIR/config.yaml"

if [ "$(id -u)" = 0 ]; then
    echo "Run this as your normal user, not with sudo." >&2
    exit 1
fi

if [ "${1:-}" = "--uninstall" ]; then
    systemctl --user disable --now pc-remote.service || true
    rm -rf "$UNIT" "$APP_DIR/pc-remote" "$APP_DIR/_internal"
    systemctl --user daemon-reload
    echo "Removed. Your config is still in $APP_DIR"
    exit 0
fi

mkdir -p "$APP_DIR" "$(dirname "$UNIT")"

# Stop a running copy before replacing its files
systemctl --user stop pc-remote.service 2>/dev/null || true
rm -rf "$APP_DIR/pc-remote" "$APP_DIR/_internal"
cp -a pc-remote/. "$APP_DIR/"

if [ ! -e "$CONFIG" ]; then
    KEY="$(od -An -N16 -tx1 /dev/urandom | tr -d ' \n')"
    (umask 077; sed "s/change-me/$KEY/" config.example.steamdeck.yaml > "$CONFIG")
    echo "Your auth key: $KEY"
fi

cat > "$UNIT" <<'UNIT_FILE'
[Unit]
Description=PC Remote command server
# Give up after repeated failures, such as a mistake in config.yaml
StartLimitIntervalSec=120
StartLimitBurst=5

[Service]
ExecStart=%h/.local/share/pc-remote/pc-remote
WorkingDirectory=%h
Restart=on-failure
RestartSec=5

[Install]
WantedBy=default.target
UNIT_FILE

# Only look at log lines written by this start
LOG="$APP_DIR/errors.txt"
touch "$LOG"
LOG_START=$(($(wc -c < "$LOG") + 1))

systemctl --user daemon-reload
systemctl --user enable pc-remote.service
systemctl --user reset-failed pc-remote.service 2>/dev/null || true
systemctl --user restart pc-remote.service

STARTED=no
for _ in $(seq 40); do
    if tail -c "+$LOG_START" "$LOG" | grep -q "Uvicorn running"; then
        STARTED=yes
        break
    fi
    systemctl --user is-active --quiet pc-remote.service || break
    sleep 0.5
done
if [ "$STARTED" = no ]; then
    echo "PC Remote did not start. Check the logs in $APP_DIR" >&2
    exit 1
fi

echo "PC Remote is running, and will start with your Steam Deck."
echo "Config and logs: $APP_DIR"
echo "After editing auth_key or port: systemctl --user restart pc-remote"
