# Mai Frame Craft

> Windows app that pulls the clearest still photos out of your videos.
>
> **Built with:** Python, OpenCV, PyQt6, PyAV · **Runs on:** Windows 10/11

![Screenshot of the app](screenshots/app.png)

## Browser version

Try it: **https://tiaressura.github.io/mai-frame-craft/**

Pick a video and it finds the clearest frames right in the browser. Nothing is uploaded. It uses the same quality checks as the Windows app, but checks up to 600 frames per video (the Windows app checks up to 4000), and it plays only formats your browser can open (MP4 and WEBM everywhere, MOV in Safari). iPhone HDR colours are converted by the browser itself.

## What it does

- Open one or more videos and choose how many photos you want ("20 photos" or "More photos").
- It measures every sampled frame (sharpness in the centre, crisp edges, brightness, colour, motion smear) and keeps the sharpest, best-exposed frame of each moment.
- Each video gets its own report. Save all photos, or select some and save those.
- Works offline: no internet, no AI models, no uploads.

## Install (Windows 10/11)

1. Install **Python 3.10 or newer** from [python.org](https://www.python.org/downloads/). In the installer, tick **"Add python.exe to PATH"**.
2. On this page click **Code → Download ZIP**, then unzip it anywhere (for example your Desktop).
3. Open the unzipped folder and double-click **`build.bat`**. It installs what it needs (internet needed this once) and builds the app. This takes a few minutes.
4. When it's done, the `dist` folder opens with **`MaiFrameCraft.exe`**. It's a single file: copy it anywhere and double-click to start. After this no internet is needed.

**Or run from source** (for developers):

```bat
pip install -r requirements.txt
python conjure_photos.py
```

## How to use

1. Click **Pick videos** (or drag videos onto the window). MOV, MP4, M4V, AVI, MKV and WEBM work.
2. Choose the goal: **20 photos** (the 20 best, spread across the video) or **More photos** (every frame that passes the checks).
3. Click **Find the clearest frames**. You can stop at any time.
4. In each report, click a photo to select it, double-click to see it big (arrow keys to browse).
5. Click **Save all to folder**, or save single photos.

The **Send selected to Mai Portrait Pick** button only works if you also have my Mai Portrait Pick app next to this one. It's not public, so you can ignore that button.

## Files

| File | What it is |
|---|---|
| `conjure_photos.py` | The whole app |
| `make_icon.py`, `conjure_icon.ico` | App icon |
| `build.bat`, `build_v2.bat`, `ConjurePhotos_V2.spec` | PyInstaller build |

---

Designed and built by Daryna Shcherbak (Mai) with AI-assisted development (Claude).
