@echo off
setlocal
cd /d "%~dp0"
echo.
echo  Mai Frame Craft - building. Nothing here needs your input.
where python >nul 2>nul || (echo Python 3.10+ not found. & pause & exit /b 1)
if not exist .venv python -m venv .venv
set "VPY=%~dp0.venv\Scripts\python.exe"
"%VPY%" -m pip install --upgrade pip >nul
"%VPY%" -m pip install -r requirements.txt pyinstaller || goto :oops
"%VPY%" -m PyInstaller --noconfirm --clean --onefile --windowed --name MaiFrameCraft ^
  --exclude-module tkinter --exclude-module matplotlib --exclude-module scipy conjure_photos.py || goto :oops
if not exist dist\MaiFrameCraft.exe goto :oops

echo  Checking it starts (3 seconds)...
start "" dist\MaiFrameCraft.exe
timeout /t 3 /nobreak >nul
tasklist /fi "imagename eq MaiFrameCraft.exe" | find /i "MaiFrameCraft.exe" >nul
if errorlevel 1 (echo  It closed by itself - something is wrong. & goto :oops)
taskkill /im MaiFrameCraft.exe /f >nul 2>nul

if exist dist\ConjurePhotos.exe del /q dist\ConjurePhotos.exe
echo.
echo  OK  MaiFrameCraft.exe built successfully at %~dp0dist\MaiFrameCraft.exe
explorer "%~dp0dist"
pause
exit /b 0
:oops
echo  The build stopped early. The old ConjurePhotos.exe was left untouched.
pause
exit /b 1
