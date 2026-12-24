#!/bin/bash
# Build script for the macOS app. Run on a Mac: bash build_mac.sh
set -euo pipefail
cd "$(dirname "$0")"

APP_NAME="pc-remote"
APP="dist/$APP_NAME.app"
PLIST="$APP/Contents/Info.plist"

echo "Cleaning old build..."
rm -rf build dist "$APP_NAME.spec"

echo "Building app with PyInstaller..."
pyinstaller --onedir --windowed \
    --icon="static/icon.ico" \
    --add-data "static:static" \
    --add-data "config.example.mac.yaml:." \
    --osx-bundle-identifier "com.pc-remote-commands.pc-remote" \
    --name "$APP_NAME" server.py

# Menu bar only, no Dock icon
plutil -replace LSUIElement -bool true "$PLIST"
# Without this, macOS silently blocks commands that control other apps
plutil -replace NSAppleEventsUsageDescription \
    -string "Commands in your config.yaml can control other apps, for example to shut down." "$PLIST"

# Editing Info.plist breaks PyInstaller's signature, so sign again
codesign --force --deep --sign - "$APP"
codesign --verify --deep --strict "$APP"

echo "Done! Built $APP"
