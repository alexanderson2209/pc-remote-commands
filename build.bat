@echo off
REM Build script for server

setlocal
set "EXE_NAME=pc-remote"

echo Cleaning old build...
rmdir /s /q build
rmdir /s /q dist
del /q "%EXE_NAME%.spec"

echo Building exe with PyInstaller...
pyinstaller --onefile --windowed --hidden-import=plyer.platforms.win.notification --icon="static\icon.ico" --add-data "static;static" --name "%EXE_NAME%" server.py

echo Copying config.yaml to dist folder...
if exist config.yaml (
    copy config.yaml dist\
) else (
    copy config.example.yaml dist\config.yaml
)

echo Done! Built dist\%EXE_NAME%.exe
pause
