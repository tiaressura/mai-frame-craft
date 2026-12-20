# Mai Frame Craft

> Windows app that pulls the clearest still photos out of your videos.
>
> **Built with:** Python, OpenCV, PyQt6, PyAV · **Runs on:** Windows 10/11

![Screenshot of the app](screenshots/app.png)

## What it does

- Open one or more videos and choose how many photos you want ("20 photos" or "More photos").
- It samples the video and keeps the sharpest, best-exposed frames.
- From every report you can send the photos on screen to Mai Posting Spell's Inbox.

## Run it

**Build a standalone app:** double-click `build.bat` (needs Python 3.10+ from python.org with "Add to PATH" ticked). After a few minutes `dist\MaiFrameCraft.exe` opens in Explorer. It is a single file you can copy anywhere.

**Run from source:**

```bat
pip install -r requirements.txt
python conjure_photos.py
```

## Files

| File | What it is |
|---|---|
| `conjure_photos.py` | The whole app |
| `make_icon.py`, `conjure_icon.ico` | App icon |
| `build.bat`, `build_v2.bat`, `ConjurePhotos_V2.spec` | PyInstaller build |

---

Designed and built by Daryna Shcherbak (Mai) with AI-assisted development (Claude).
