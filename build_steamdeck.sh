#!/bin/bash
# Build script for the Steam Deck. Run on x86-64 Linux: bash build_steamdeck.sh
set -euo pipefail
cd "$(dirname "$0")"

NAME="pc-remote"
PACKAGE="pc-remote-steamdeck"

echo "Cleaning old build..."
rm -rf build dist "$NAME.spec"

echo "Building with PyInstaller..."
# Not --onefile: that unpacks to /tmp, where SteamOS deletes old files even
# while the program is running
pyinstaller --onedir \
    --exclude-module pystray --exclude-module PIL --exclude-module plyer \
    --name "$NAME" server.py

mkdir "dist/$PACKAGE"
cp -a "dist/$NAME" install_steamdeck.sh config.example.steamdeck.yaml "dist/$PACKAGE/"
chmod +x "dist/$PACKAGE/install_steamdeck.sh"
tar -czf "dist/$PACKAGE.tar.gz" -C dist "$PACKAGE"

echo "Done! Built dist/$PACKAGE.tar.gz"
