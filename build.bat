@echo off
setlocal
cd /d "%~dp0"
title Mai Frame Craft - build
echo.
echo  Mai Frame Craft - building. Nothing here needs your input.
echo.

set "WHY=Python 3.10 or newer was not found. Install it from python.org and tick Add to PATH."
where python >nul 2>nul || goto :oops

echo  [1/5] Cleaning old build files...
if exist build rmdir /s /q build
if exist __pycache__ rmdir /s /q __pycache__
if exist MaiFrameCraft.spec del /q MaiFrameCraft.spec
if exist dist\MaiFrameCraft.exe del /q dist\MaiFrameCraft.exe
if exist dist\MaiFrameCraft.exe (
  set "WHY=MaiFrameCraft.exe is still open. Close the app, then run this again."
  goto :oops
)

echo  [2/5] Preparing the private Python environment...
rem The venv's own python.exe is called by path (not activate.bat), so renaming this folder never breaks it.
set "VPY=%~dp0.venv\Scripts\python.exe"
set "WHY=Could not create the Python environment (.venv). Rename the .venv folder to .venv_old and run again."
if not exist "%VPY%" python -m venv .venv
if not exist "%VPY%" goto :oops
"%VPY%" -m pip install --upgrade pip >nul 2>nul

echo  [3/5] Installing dependencies (downloads only if something is missing)...
set "WHY=Installing the dependencies failed. Check your internet connection and run again."
"%VPY%" -m pip install -r requirements.txt pyinstaller
if errorlevel 1 goto :oops

echo  [4/5] Making the app icon...
set "WHY=Could not make conjure_icon.ico. Make sure make_icon.py is in this folder."
if not exist conjure_icon.ico "%VPY%" make_icon.py conjure_icon.ico
if not exist conjure_icon.ico goto :oops

echo  [5/5] Building MaiFrameCraft.exe (a few minutes)...
set "WHY=PyInstaller stopped with an error. Scroll up to read it. Your old exe files were left untouched."
"%VPY%" -m PyInstaller --noconfirm --clean --onefile --windowed --icon=conjure_icon.ico --name=MaiFrameCraft ^
  --add-data "conjure_icon.ico;." ^
  --collect-all av ^
  --exclude-module tkinter --exclude-module matplotlib --exclude-module scipy ^
  conjure_photos.py
if errorlevel 1 goto :oops
set "WHY=The build finished but dist\MaiFrameCraft.exe is missing."
if not exist dist\MaiFrameCraft.exe goto :oops

if exist dist\ConjurePhotos_V3.exe del /q dist\ConjurePhotos_V3.exe
if exist build rmdir /s /q build
if exist MaiFrameCraft.spec del /q MaiFrameCraft.spec

color 0A
echo.
echo  [OK] Built: %~dp0dist\MaiFrameCraft.exe
echo  Tip: if a pinned taskbar icon looks old, unpin it and pin the new exe again.
echo.
explorer "%~dp0dist"
pause
exit /b 0

:oops
color 0D
echo.
echo  [!] %WHY%
echo  Nothing is broken. Fix the point above and run build.bat again.
pause
exit /b 1
