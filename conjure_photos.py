"""
Mai Frame Craft — pull the clearest still images out of your videos.

Calm, static, dark single-column UI (styled after "Frost Take").
No red anywhere: purple = stop / problem, soft orange = gentle warning,
teal/green = ready / success, blue = info.

100% offline: NO network calls, NO model downloads, NO system sounds.
Everything is classic OpenCV + NumPy maths (centre-weighted Tenengrad).

V3: batch processing (one report per video), in-app viewer with arrow keys,
on-screen "Analysis Finished" message, every score labelled.
V3.1: motion-blur (directional smear) detection, stricter Focus Precision.
V4.5: HDR iPhone videos (HLG / Dolby Vision) are converted to normal screen colours before saving.
V4.4: click a photo to select it, double-click to open the viewer; Send sends the selected photos.
V4.3: "Send to Mai Portrait Pick" button on every report.
V4.2: choose the goal before analysis: 20 photos (spread across the video) or More photos.
V4.1: "Show: All Passing / Top 20 Best" toggle on every report.
V4: every frame that passes the quality checks is shown (no fixed 20), with a
minimum of 3; per-photo save button; embedded .ico + taskbar identity.
"""
import math
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import time

import cv2
import numpy as np
try:
    import av          # reads the real 10-bit data of HDR phone videos
except Exception:      # not installed: HDR videos fall back to OpenCV's colours, with a note on the report
    av = None
from PyQt6.QtCore import QPointF, Qt, QThread, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QIcon, QImage, QPainter, QPixmap, QPolygonF
from PyQt6.QtWidgets import (
    QApplication, QDialog, QFileDialog, QFrame, QGridLayout, QHBoxLayout, QLabel,
    QProgressBar, QPushButton, QScrollArea, QVBoxLayout, QWidget,
)

APP_NAME = "Mai Frame Craft"
APP_VERSION = "4.5"
TOP_BEST = 20              # size of the "Top 20 Best" view
MIN_FRAMES = 3             # if fewer than this pass, the best ones are shown anyway
MIN_GAP_SECONDS = 0.5      # two chosen frames are never closer than this (no 15 copies of one moment)
LONG_VIDEO_SECONDS = 180   # above this, the focus bar is tightened toward the target density
TARGET_PER_MINUTE = 5
FOCUS_LEVELS = (0.75, 0.80, 0.85, 0.90, 0.95, 1.0, 1.1, 1.2, 1.35, 1.5, 1.75, 2.0)   # x the video's top-decile crispness
MIN_BRIGHTNESS = 20        # mean grey level below this = too dark to be useful
SCORE_WIDTH = 960          # frames are shrunk to this width for scoring (fast, consistent)
MAX_SAMPLES = 4000         # very long videos are sampled, never skipped
THUMB_W = 300
JPEG_QUALITY = 95
CENTER_KEEP = 0.60         # score only the centre 60 % (outer 20 % each side ignored: iPhone bokeh)
MIN_SATURATION = 15        # average HSV saturation (0-255) below this = washed out / foggy
OVEREXPOSED_LEVEL = 240    # a pixel brighter than this is "blown out"
OVEREXPOSED_FRACTION = 0.95
COLS = 3
PORTRAIT_PICK_MAX = 200      # Mai Portrait Pick accepts at most 200 photos
SMEAR_RATIO_ABS = 0.10       # directional-energy ratio below this (and soft) = streaky
SMEAR_RATIO_REL = 0.60       # ...or below 60 % of this video's typical ratio (and soft) = streaky
VIDEO_EXT = {".mov", ".mp4", ".m4v", ".avi", ".mkv", ".webm", ".3gp"}
AUDIO_EXT = {".m4a", ".mp3", ".wav", ".aac", ".caf", ".flac", ".ogg"}

# ---- AUDHD-safe palette (no red anywhere) -------------------------------
BG = "#0e0f12"
PANEL = "#16181d"
WELL = "#0b0c0f"
LINE = "#2a2d35"
TEXT = "#f1f4f8"
MUTED = "#98a2b3"
TEAL = "#5fd4c4"
PURPLE = "#b18cff"
ORANGE = "#ffb07a"
BLUE = "#8cc8ff"

def resource_path(name):
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, name)


def make_icon():
    """Alchemy-book-with-sparkles icon: the bundled .ico if present, else drawn in code."""
    try:
        ico = resource_path("conjure_icon.ico")
        if os.path.isfile(ico):
            icon = QIcon(ico)
            if not icon.isNull():
                return icon
    except Exception:
        pass
    try:
        pm = QPixmap(64, 64)
        pm.fill(Qt.GlobalColor.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)

        def poly(color, pts):
            p.setBrush(QColor(color))
            p.drawPolygon(QPolygonF([QPointF(x, y) for x, y in pts]))

        p.setBrush(QColor(PANEL))
        p.drawEllipse(1, 1, 62, 62)
        poly(TEAL, [(15, 21), (32, 25), (49, 21), (49, 47), (32, 51), (15, 47)])        # cover
        poly(PURPLE, [(17, 23), (32, 27), (47, 23), (47, 45), (32, 49), (17, 45)])      # pages
        poly(BG, [(31, 27), (33, 27), (33, 49), (31, 49)])                              # spine

        def star(cx, cy, r, color):
            k = r * 0.28
            poly(color, [(cx, cy - r), (cx + k, cy - k), (cx + r, cy), (cx + k, cy + k),
                         (cx, cy + r), (cx - k, cy + k), (cx - r, cy), (cx - k, cy - k)])

        star(32, 14, 9, "#ffffff")
        star(48, 12, 4, ORANGE)
        star(17, 13, 3.5, BLUE)
        p.end()
        return QIcon(pm)
    except Exception:
        return QIcon()


# =========================================================================
# Engine (no Qt in here, so it is easy to test)
# =========================================================================
def app_dir():
    """Folder this app lives in (the exe folder when built, the script folder otherwise)."""
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


def portrait_pick_exe():
    """Sibling app, found relatively: ..\\Mai Portrait Pick\\dist\\MaiPortraitPick\\MaiPortraitPick.exe
    (also works when this exe sits in its own dist folder)."""
    here = app_dir()
    for up in (here, os.path.dirname(here)):
        cand = os.path.normpath(os.path.join(up, "..", "Mai Portrait Pick", "dist", "MaiPortraitPick", "MaiPortraitPick.exe"))
        if os.path.isfile(cand):
            return cand
    return None


def handoff_root():
    base = os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), ".local", "share")
    return os.path.join(base, "MaiFrameCraft", "to_portrait_pick")


class UserStop(Exception):
    pass


class GentleError(Exception):
    """A message that is safe and kind to show the person as-is."""


def safe_path(path):
    """OpenCV on Windows can't open non-ASCII paths; the 8.3 short path always works."""
    try:
        path.encode("ascii")
        return path
    except UnicodeEncodeError:
        pass
    if sys.platform.startswith("win"):
        try:
            import ctypes
            buf = ctypes.create_unicode_buffer(32768)
            if ctypes.windll.kernel32.GetShortPathNameW(path, buf, 32768):
                return buf.value
        except Exception:
            pass
    return path


def frame_metrics(frame):
    """Centre-weighted Tenengrad analysis. Only the centre 60 % of the frame is looked at
    (the outer 20 % on every side is ignored: iPhone focus is central, edge blur is bokeh).

    Returns a dict:
      clarity    raw Tenengrad (RMS edge strength) -> used for ranking
      precision  raw 90th-percentile edge strength  -> how crisp the sharpest edges are
      brightness mean grey level 0-255
      saturation mean HSV saturation 0-255
      over       fraction of blown-out pixels
      lap        Laplacian variance (general focus)
      aniso      directional balance 0-1: weakest / strongest edge strength over 4 directions
                 (0, 45, 90, 135 degrees). Low = edges survive in some directions but are
                 wiped out in one = motion smear. Soft focus lowers all directions equally.
      smear_dir  which direction the smear runs along
    """
    h, w = frame.shape[:2]
    if w > SCORE_WIDTH:
        frame = cv2.resize(frame, (SCORE_WIDTH, max(1, int(h * SCORE_WIDTH / w))), interpolation=cv2.INTER_AREA)
        h, w = frame.shape[:2]
    m = (1.0 - CENTER_KEEP) / 2.0
    y0, y1, x0, x1 = int(h * m), int(h * (1 - m)), int(w * m), int(w * (1 - m))
    crop = frame[y0:y1, x0:x1]
    gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
    gx = cv2.Sobel(gray, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(gray, cv2.CV_32F, 0, 1, ksize=3)
    energy = gx * gx + gy * gy
    gd1, gd2 = (gx + gy) * 0.70710678, (gx - gy) * 0.70710678
    dirs = [float(np.mean(gx * gx)), float(np.mean(gd1 * gd1)), float(np.mean(gy * gy)), float(np.mean(gd2 * gd2))]
    dmax = max(dirs)
    return {
        "lap": float(cv2.Laplacian(gray, cv2.CV_32F).var()),
        "aniso": (min(dirs) / dmax) if dmax > 0 else 1.0,
        "smear_dir": ["horizontal", "diagonal", "vertical", "diagonal"][dirs.index(min(dirs))],
        "clarity": math.sqrt(float(np.mean(energy))),
        "precision": float(np.percentile(np.sqrt(energy), 90)),
        "brightness": float(gray.mean()),
        "saturation": float(cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)[:, :, 1].mean()),
        "over": float(np.mean(gray > OVEREXPOSED_LEVEL)),
    }


def judge_frames(every):
    """Second pass, once the whole video has been measured, so each frame is judged against
    its own video. Sets m["smear"] (directional motion blur) and m["focus_ok"] (crisp enough)."""
    if not every:
        return 0
    med_ratio = float(np.median([m["aniso"] for _, m in every]))
    med_lap = float(np.median([m["lap"] for _, m in every]))
    crisp_ref = float(np.percentile([m["precision"] for _, m in every], 90)) or 1.0
    for _, m in every:
        streaky = m["aniso"] < SMEAR_RATIO_ABS or m["aniso"] < SMEAR_RATIO_REL * med_ratio
        m["smear"] = bool(streaky and m["lap"] < med_lap)        # directional AND softer than usual
        m["prec_ratio"] = m["precision"] / crisp_ref
        m["focus_ok"] = m["prec_ratio"] >= FOCUS_LEVELS[0]
    return sum(m["smear"] for _, m in every)


def passes(m, keep):
    """All quality checks. Motion-smeared frames are rejected here, BEFORE any scoring/ranking."""
    return (not m["smear"] and m["prec_ratio"] >= keep and m["saturation"] >= MIN_SATURATION
            and m["over"] <= OVEREXPOSED_FRACTION and m["brightness"] >= MIN_BRIGHTNESS)


def spaced(cands, min_gap):
    """Keep the best frame of every moment: greedy by clarity, never closer than min_gap frames."""
    chosen = []
    for item in sorted(cands, key=lambda t: t[1]["clarity"], reverse=True):
        if all(abs(item[0] - c[0]) >= min_gap for c in chosen):
            chosen.append(item)
    return chosen


def select_frames(every, fps, total, goal="more"):
    """Dynamic selection. Returns (chosen, info) where chosen = [(index, metrics)] ranked best-first.
    - goal "more": every frame that passes ALL checks is kept (one per moment), no fixed cap
    - goal "top20": the best TOP_BEST passing frames, spread across the whole video
    - long videos (goal "more" only) (> 3 min): focus bar tightened (only while >= ~5/min remain)
    - fewer than MIN_FRAMES pass: the best remaining frames fill up to MIN_FRAMES
    """
    min_gap = max(1, int(round(MIN_GAP_SECONDS * fps)))
    duration = total / fps
    keep = FOCUS_LEVELS[0]
    chosen = spaced([t for t in every if passes(t[1], keep)], min_gap)
    if goal == "top20":
        cands = [t for t in every if passes(t[1], keep)]
        gap = max(min_gap, int(total / (2.0 * TOP_BEST)))        # start wide so the 20 are spread out...
        while True:
            chosen = spaced(cands, gap)
            if len(chosen) >= TOP_BEST or gap <= min_gap:
                break
            gap = max(min_gap, gap // 2)                          # ...and relax until there are enough
        chosen = chosen[:TOP_BEST]
    elif duration > LONG_VIDEO_SECONDS:
        target = max(MIN_FRAMES, int(round(TARGET_PER_MINUTE * duration / 60.0)))
        for k in FOCUS_LEVELS[1:]:
            if len(chosen) <= target:
                break
            nxt = spaced([t for t in every if passes(t[1], k)], min_gap)
            if len(nxt) < target:
                break
            chosen, keep = nxt, k
    for _, m in every:
        m["focus_ok"] = m["prec_ratio"] >= keep
    n_pass = len(chosen)
    if n_pass < MIN_FRAMES:
        have = {i for i, _ in chosen}
        rest = [t for t in every if t[0] not in have]
        if rest:
            chosen = chosen + pick_spread(rest, MIN_FRAMES - n_pass, total)
    # frames that passed come first (best clarity first), then any fill-in frames
    ranked = (sorted(chosen[:n_pass], key=tier_key, reverse=True)
              + sorted(chosen[n_pass:], key=tier_key, reverse=True))
    return ranked, {"passed": n_pass, "focus_bar": keep, "tuned": keep > FOCUS_LEVELS[0]}


def tier_key(t):
    """Crisp & smear-free frames always outrank the rest; then by clarity."""
    m = t[1]
    return (0 if (m["smear"] or not m["focus_ok"]) else 1, m["clarity"])


def motion_text(r):
    if r["motion_pass"]:
        return "Motion Blur Status: Pass"
    return f"Motion Blur Status: Fail — {r['motion_note']}"


def to10(x, scale):
    """Map a raw, open-ended measurement onto an easy 0-10 scale (saturating curve)."""
    return round(10.0 * (1.0 - math.exp(-max(0.0, x) / scale)), 1)


def readable(m, best):
    """Human-friendly labelled scores (all out of 10) for one frame."""
    clarity = to10(m["clarity"], 35.0)
    precision = to10(m["precision"], 120.0)
    colour = to10(m["saturation"], 60.0)
    br = m["brightness"]
    bright_word = "Dark" if br < 60 else "Bright" if br > 200 else "OK"
    ratio = m["clarity"] / best if best > 0 else 0
    sharp = "High" if ratio >= 0.85 else "Medium" if ratio >= 0.6 else "Fair"
    blur = {"High": "Low", "Medium": "Medium", "Fair": "High"}[sharp]
    return {
        "clarity": clarity, "precision": precision, "colour": colour,
        "brightness_word": bright_word, "brightness_val": int(round(br)),
        "motion_pass": not m["smear"],
        "motion_note": f"Detected directional smear ({m['smear_dir']})" if m["smear"] else "",
        "focus_ok": m["focus_ok"],
        "tip": f"Sharpness: {sharp} | Brightness: {bright_word} | Blur: {blur}",
    }


def pick_spread(scored, n, total_frames):
    """Best n by clarity, spaced apart in time. Relax the spacing if the video is too short."""
    order = sorted(scored, key=tier_key, reverse=True)
    gap = total_frames / (n * 2.0)
    while True:
        chosen = []
        for item in order:
            if all(abs(item[0] - c[0]) >= gap for c in chosen):
                chosen.append(item)
                if len(chosen) == n:
                    break
        if len(chosen) == n or gap < 1:
            return sorted(chosen, key=tier_key, reverse=True)
        gap /= 2


def make_result(frame, idx, fps, rank, m, passed, best, out_dir):
    """Write one frame (BGR) as a full-resolution JPEG and build its report entry."""
    ok, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, JPEG_QUALITY])
    if not ok:
        return None
    fpath = os.path.join(out_dir, f"frame_{rank:03d}.jpg")
    with open(fpath, "wb") as fh:
        fh.write(buf.tobytes())
    h, w = frame.shape[:2]
    th = cv2.resize(frame, (THUMB_W, max(1, int(h * THUMB_W / w))), interpolation=cv2.INTER_AREA)
    th = cv2.cvtColor(th, cv2.COLOR_BGR2RGB)
    r = {"rank": rank, "index": idx, "time": idx / fps, "path": fpath,
         "thumb": th, "size": (w, h), "passed": passed}
    r.update(readable(m, best))
    return r


def save_frames_cv2(path, want, out_dir, fps, best, should_stop, progress):
    """Normal route: frames as OpenCV decodes them."""
    last_needed = max(want)
    cap = cv2.VideoCapture(safe_path(path))
    results = []
    idx = 0
    try:
        while idx <= last_needed:
            if should_stop():
                raise UserStop()
            if not cap.grab():
                break
            if idx in want:
                ok, frame = cap.retrieve()
                if ok and frame is not None:
                    rank, m, passed = want[idx]
                    r = make_result(frame, idx, fps, rank, m, passed, best, out_dir)
                    if r:
                        results.append(r)
                progress(0.86 + 0.14 * len(results) / len(want), f"Saving frame {len(results)}/{len(want)}…")
            idx += 1
    finally:
        cap.release()
    return results


def save_frames_hdr(path, want, out_dir, fps, best, should_stop, progress, colour):
    """HDR route: decode the real 10-bit data and convert it to normal colours. Raises if anything is off,
    and the caller then falls back to the normal route."""
    last_needed = max(want)
    container = av.open(path)
    results = []
    try:
        stream = container.streams.video[0]
        try:
            stream.thread_type = "AUTO"
        except Exception:
            pass
        turns = None
        for idx, frame in enumerate(container.decode(stream)):
            if should_stop():
                raise UserStop()
            if idx == 0:
                turns = hdr_rotation(path, hdr_planes(frame), colour)
                if turns is None:
                    raise RuntimeError("could not match the HDR frame to the video orientation")
            if idx in want:
                rank, m, passed = want[idx]
                y, cb, cr = hdr_planes(frame)
                bgr = np.ascontiguousarray(np.rot90(hlg_to_sdr_bgr(y, cb, cr, full_range=colour[3], matrix=colour[2]), turns))
                r = make_result(bgr, idx, fps, rank, m, passed, best, out_dir)
                if r:
                    results.append(r)
                progress(0.86 + 0.14 * len(results) / len(want), f"Saving frame {len(results)}/{len(want)} (converting HDR colours)…")
            if idx >= last_needed:
                break
    finally:
        container.close()
    if len(results) != len(want):
        raise RuntimeError("HDR decode did not reach every chosen frame")
    return results


def analyze_video(path, out_dir, should_stop, progress, goal="more"):
    """progress(fraction 0..1, message). Returns (results, info)."""
    ext = os.path.splitext(path)[1].lower()
    if ext in AUDIO_EXT:
        raise GentleError("That one is audio only, so there are no pictures in it.")

    progress(0.0, "Reading file…")
    cap = cv2.VideoCapture(safe_path(path))
    if not cap.isOpened():
        raise GentleError("This file couldn't be opened. Try a .mov or .mp4 from your phone.")
    total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    fps = cap.get(cv2.CAP_PROP_FPS) or 0
    if total <= 0 or fps <= 0:
        cap.release()
        raise GentleError("No video frames were found in this file. Is it audio only?")
    stride = max(1, math.ceil(total / MAX_SAMPLES))
    n_samples = math.ceil(total / stride)

    every = []                  # (index, metrics)
    idx = 0
    done = 0
    try:
        while True:
            if should_stop():
                raise UserStop()
            if not cap.grab():
                break
            if idx % stride == 0:
                ok, frame = cap.retrieve()
                if ok and frame is not None:
                    m = frame_metrics(frame)
                    every.append((idx, m))
                done += 1
                if done % 5 == 0 or done == n_samples:
                    progress(0.85 * min(1.0, done / n_samples),
                             f"Analyzing frame {min(done, n_samples)}/{n_samples}…")
            idx += 1
    finally:
        cap.release()

    if not every:
        raise GentleError("No readable frames were found in this file.")
    total = idx  # the true count
    smeared = judge_frames(every)
    best = max(m["clarity"] for _, m in every)
    chosen, sel = select_frames(every, fps, total, goal)
    want = {i: (rank + 1, m, rank < sel["passed"]) for rank, (i, m) in enumerate(chosen)}
    last_needed = max(want)

    progress(0.86, "Saving the clearest frames…")
    os.makedirs(out_dir, exist_ok=True)
    results, hdr_state = None, None
    colour = video_colour(path)
    if colour and colour[1] == 18:                       # HLG = iPhone HDR / Dolby Vision
        if av is None:
            hdr_state = "unavailable"
        else:
            try:
                results = save_frames_hdr(path, want, out_dir, fps, best, should_stop, progress, colour)
                hdr_state = "converted"
            except UserStop:
                raise
            except Exception:
                results, hdr_state = None, "unavailable"
    if results is None:
        results = save_frames_cv2(path, want, out_dir, fps, best, should_stop, progress)

    results.sort(key=lambda r: r["rank"])
    info = {"frames": total, "fps": fps, "duration": total / fps, "analyzed": len(every),
            "smeared": smeared, "passed": sel["passed"], "focus_bar": sel["focus_bar"], "tuned": sel["tuned"], "goal": goal,
            "hdr": hdr_state}
    return results, info


# ---- HDR (HLG / Dolby Vision) phone videos -> normal screen colours --------------------
HLG_A, HLG_B, HLG_C = 0.17883277, 0.28466892, 0.55991073
M2020_TO_709 = np.array([[1.6605, -0.5876, -0.0728],
                         [-0.1246, 1.1329, -0.0083],
                         [-0.0182, -0.1006, 1.1187]], np.float32)
KR_KB = {9: (0.2627, 0.0593), 1: (0.2126, 0.0722), 6: (0.299, 0.114)}   # colour-matrix id -> (Kr, Kb)
HDR_EXPOSURE = 2.0         # how bright the converted picture is (diffuse white = 1.0 before the highlight curve)


def video_colour(path):
    """Colour tags of a MOV/MP4 ('colr' box): (primaries, transfer, matrix, full_range) or None.
    transfer 18 = HLG (iPhone HDR / Dolby Vision), 16 = PQ, 1 = normal."""
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as fh:
            chunks = [fh.read(4 << 20)]
            if size > (4 << 20):
                fh.seek(max(4 << 20, size - (16 << 20)))
                chunks.append(fh.read())
    except OSError:
        return None
    first = None
    for data in chunks:
        for m in re.finditer(rb"colr(nclc|nclx)", data):
            o = m.end()
            if len(data) < o + 7:
                continue
            p, t, mx = struct.unpack(">HHH", data[o:o + 6])
            vals = (p, t, mx, bool(m.group(1) == b"nclx" and data[o + 6] & 0x80))
            if re.search(rb"hvc1|hev1|dvh1|dvhe|avc1", data[max(0, m.start() - 800):m.start()]):
                return vals            # the one that belongs to the video track
            first = first or vals
    return first


def hdr_planes(frame):
    """(y, cb, cr) as contiguous uint16 arrays from a decoded 10-bit 4:2:0 frame."""
    if frame.format.name != "yuv420p10le":
        frame = frame.reformat(format="yuv420p10le")
    w, h = frame.width, frame.height
    cw, ch = (w + 1) // 2, (h + 1) // 2
    out = []
    for pl, pw, ph in zip(frame.planes, (w, cw, cw), (h, ch, ch)):
        a = np.frombuffer(pl, dtype=np.uint16).reshape(-1, pl.line_size // 2)[:ph, :pw]
        out.append(np.ascontiguousarray(a))
    return out


def _hable(x):
    A, B, C, D, E, F = 0.15, 0.50, 0.10, 0.20, 0.02, 0.30
    return ((x * (A * x + C * B) + D * E) / (x * (A * x + B) + D * F)) - E / F


def hlg_to_sdr_bgr(y, cb, cr, bits=10, full_range=False, matrix=9, exposure=HDR_EXPOSURE, stripe=256):
    """HLG BT.2020 10-bit 4:2:0 planes -> 8-bit BGR in normal sRGB / BT.709 colours."""
    h, w = y.shape
    kr, kb = KR_KB.get(matrix, KR_KB[9])
    kg = 1.0 - kr - kb
    cbf = cv2.resize(cb, (w, h), interpolation=cv2.INTER_LINEAR)
    crf = cv2.resize(cr, (w, h), interpolation=cv2.INTER_LINEAR)
    sh = bits - 8
    if full_range:
        yo, ys, co, cs = 0.0, float((1 << bits) - 1), float(1 << (bits - 1)), float((1 << bits) - 1)
    else:
        yo, ys, co, cs = 16.0 * (1 << sh), 219.0 * (1 << sh), float(1 << (bits - 1)), 224.0 * (1 << sh)
    wh = float(_hable(np.float32(4.926 * exposure)))      # the brightest HLG highlight (1000 nit) -> 1.0
    out = np.empty((h, w, 3), np.uint8)
    for r0 in range(0, h, stripe):                         # in stripes: keeps memory use small
        r1 = min(h, r0 + stripe)
        Y = (y[r0:r1].astype(np.float32) - yo) / ys
        Cb = (cbf[r0:r1].astype(np.float32) - co) / cs
        Cr = (crf[r0:r1].astype(np.float32) - co) / cs
        R = Y + 2 * (1 - kr) * Cr
        B = Y + 2 * (1 - kb) * Cb
        G = (Y - kr * R - kb * B) / kg
        rgb = np.clip(np.stack([R, G, B], -1), 0, 1)
        lin = np.where(rgb <= 0.5, rgb * rgb / 3.0, (np.exp((rgb - HLG_C) / HLG_A) + HLG_B) / 12.0)   # HLG -> scene light
        lum = (0.2627 * lin[..., 0] + 0.6780 * lin[..., 1] + 0.0593 * lin[..., 2])[..., None]
        disp = lin * np.power(np.maximum(lum, 1e-6), 0.2)   # HLG display light (1000 nit screen), 1.0 = 1000 nit
        disp = disp * (1000.0 / 203.0)                      # SDR reference white (203 nit) -> 1.0
        disp = np.maximum(disp @ M2020_TO_709.T, 0)         # primaries BT.2020 -> BT.709
        l = (0.2126 * disp[..., 0] + 0.7152 * disp[..., 1] + 0.0722 * disp[..., 2])[..., None]
        disp = np.clip(disp * (_hable(l * exposure) / wh / np.maximum(l, 1e-6)), 0, 1)   # soft highlight roll-off
        srgb = np.where(disp <= 0.0031308, disp * 12.92, 1.055 * np.power(disp, 1 / 2.4) - 0.055)
        out[r0:r1] = (np.clip(srgb, 0, 1)[..., ::-1] * 255.0 + 0.5).astype(np.uint8)
    return out


def hdr_rotation(path, planes, colour):
    """Quarter turns (np.rot90 k) that turn the raw HDR frame into the upright picture OpenCV shows.
    Found by comparing the first frame both ways; None if it can't be told for sure."""
    cap = cv2.VideoCapture(safe_path(path))
    try:
        ok, ref = cap.read()
    finally:
        cap.release()
    if not ok or ref is None:
        return None
    y, cb, cr = planes
    h, w = y.shape
    sw, sh = max(2, (w // 8) // 2 * 2), max(2, (h // 8) // 2 * 2)
    small = hlg_to_sdr_bgr(cv2.resize(y, (sw, sh), interpolation=cv2.INTER_AREA),
                           cv2.resize(cb, (sw // 2, sh // 2), interpolation=cv2.INTER_AREA),
                           cv2.resize(cr, (sw // 2, sh // 2), interpolation=cv2.INTER_AREA),
                           full_range=colour[3], matrix=colour[2])
    a0 = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
    b = cv2.resize(cv2.cvtColor(ref, cv2.COLOR_BGR2GRAY), (64, 64), interpolation=cv2.INTER_AREA).astype(np.float32)
    ratio = ref.shape[0] / ref.shape[1]
    best, best_k = -1.0, None
    for k in range(4):
        g = np.rot90(a0, k)
        if abs(g.shape[0] / g.shape[1] - ratio) > 0.03:
            continue
        a = cv2.resize(np.ascontiguousarray(g), (64, 64), interpolation=cv2.INTER_AREA).astype(np.float32)
        sa, sb = a.std(), b.std()
        if sa < 1e-3 or sb < 1e-3:
            continue
        score = float(np.mean((a - a.mean()) / sa * (b - b.mean()) / sb))
        if score > best:
            best, best_k = score, k
    return best_k if best > 0.5 else None


def clean_name(path):
    stem = os.path.splitext(os.path.basename(path))[0]
    return re.sub(r"[^\w\-. ]+", "_", stem)[:40] or "video"


# =========================================================================
# Background thread: the whole batch, one video at a time
# =========================================================================
class Worker(QThread):
    video_started = pyqtSignal(int)
    progress = pyqtSignal(int, float, str)          # video index, fraction within video, message
    video_done = pyqtSignal(int, list, dict)
    video_failed = pyqtSignal(int, str)
    finished_batch = pyqtSignal(bool)               # True if the person pressed stop

    def __init__(self, files, session_dir, goal="more"):
        super().__init__()
        self.files, self.session, self.goal = files, session_dir, goal

    def run(self):
        stopped = False
        for i, path in enumerate(self.files):
            if self.isInterruptionRequested():
                stopped = True
                break
            self.video_started.emit(i)
            out = os.path.join(self.session, f"{i + 1:02d}_{clean_name(path)}")
            try:
                res, info = analyze_video(path, out, self.isInterruptionRequested,
                                          lambda p, m, i=i: self.progress.emit(i, p, m), self.goal)
                self.video_done.emit(i, res, info)
            except UserStop:
                stopped = True
                break
            except GentleError as e:
                self.video_failed.emit(i, str(e))
            except Exception as e:  # never crash the window
                self.video_failed.emit(i, f"Something unexpected happened with this video. ({type(e).__name__})")
        self.finished_batch.emit(stopped)


# =========================================================================
# UI pieces
# =========================================================================
STYLE = f"""
QWidget {{ background: {BG}; color: {TEXT}; font-family: 'Segoe UI', 'Segoe UI Emoji', 'Helvetica Neue', Arial, sans-serif; font-size: 15px; }}
QScrollArea {{ border: none; }}
QFrame#panel {{ background: {PANEL}; border: 2px solid {LINE}; border-radius: 22px; }}
QFrame#panel[flash="true"] {{ border: 2px solid {PURPLE}; }}
QFrame#panel QLabel {{ background: transparent; }}
QLabel#eyebrow {{ color: {MUTED}; font-size: 11px; font-weight: 700; letter-spacing: 3px; }}
QLabel#title {{ font-size: 30px; font-weight: 800; letter-spacing: 5px; }}
QLabel#muted {{ color: {MUTED}; font-size: 13px; }}
QLabel#local {{ color: {TEAL}; font-size: 12px; font-weight: 600; }}
QLabel#big {{ font-size: 22px; font-weight: 800; }}
QLabel#queue {{ background: {WELL}; border: 1px solid {LINE}; border-radius: 14px; padding: 10px 14px; font-size: 13px; }}
QPushButton {{ border-radius: 16px; font-weight: 700; }}
QPushButton#pick {{ background: {WELL}; border: 2px dashed {BLUE}; color: {TEXT}; font-size: 20px; min-height: 80px; }}
QPushButton#pick:hover {{ background: #12151b; }}
QPushButton#pick:disabled {{ color: {MUTED}; border-color: {LINE}; }}
QPushButton#pick[drag="true"] {{ border-color: {TEAL}; background: #10201f; }}
QPushButton#pick[has="true"] {{ border-style: solid; border-color: {TEAL}; }}
QPushButton#go {{ background: {TEAL}; color: #08201c; font-size: 17px; min-height: 52px; border: none; }}
QPushButton#go:hover {{ background: #78e2d3; }}
QPushButton#go:disabled {{ background: #1c2a29; color: #4d6b67; }}
QPushButton#stop {{ background: transparent; color: {PURPLE}; border: 2px solid {PURPLE}; font-size: 16px; min-height: 44px; }}
QPushButton#stop:hover {{ background: #241c36; }}
QPushButton#stop:disabled {{ color: #4a4260; border-color: #2c2840; }}
QPushButton#save {{ background: {TEAL}; color: #08201c; font-size: 16px; min-height: 48px; border: none; }}
QPushButton#save:hover {{ background: #78e2d3; }}
QPushButton#nav {{ background: {WELL}; color: {TEXT}; border: 1px solid {LINE}; font-size: 15px; min-height: 40px; padding: 0 18px; }}
QPushButton#nav:hover {{ border-color: {BLUE}; }}
QProgressBar {{ background: {WELL}; border: 1px solid {LINE}; border-radius: 7px; max-height: 14px; min-height: 14px; }}
QProgressBar::chunk {{ background: {TEAL}; border-radius: 6px; }}
QFrame#tile {{ background: {WELL}; border: 2px solid {LINE}; border-radius: 16px; }}
QFrame#tile QLabel {{ background: transparent; }}
QFrame#tile:hover {{ border-color: {BLUE}; }}
QFrame#tile[picked="true"] {{ background: #10201f; border: 2px solid {TEAL}; }}
QLabel#picked {{ background: {TEAL}; color: #08201c; font-weight: 800; font-size: 12px; border-radius: 8px; padding: 1px 8px; }}
QPushButton#seg {{ background: {WELL}; color: {MUTED}; border: 2px solid {LINE}; border-radius: 12px; font-size: 13px; min-height: 30px; padding: 0 16px; }}
QPushButton#seg:disabled {{ color: #4a4f5a; border-color: #20232a; }}
QPushButton#seg:hover {{ border-color: {PURPLE}; color: {TEXT}; }}
QPushButton#seg[active="true"] {{ background: #241c36; color: {TEXT}; border: 2px solid {PURPLE}; }}
QPushButton#dl {{ background: rgba(14,15,18,215); color: {TEXT}; border: 1px solid {LINE}; border-radius: 8px; font-size: 13px; padding: 0; }}
QPushButton#dl:hover {{ background: #241c36; border: 1px solid {PURPLE}; }}
QLabel#score {{ background: rgba(14,15,18,215); color: {TEAL}; font-weight: 800; font-size: 12px; border-radius: 8px; padding: 1px 6px; }}
QFrame#toast {{ background: {PANEL}; border: 2px solid {TEAL}; border-radius: 22px; }}
QFrame#toast QLabel {{ background: transparent; }}
QScrollBar:vertical {{ background: {BG}; width: 12px; }}
QScrollBar::handle:vertical {{ background: {LINE}; border-radius: 6px; min-height: 30px; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
QToolTip {{ background: {PANEL}; color: {TEXT}; border: 1px solid {BLUE}; padding: 6px; }}
"""


def panel():
    f = QFrame()
    f.setObjectName("panel")
    lay = QVBoxLayout(f)
    lay.setContentsMargins(20, 18, 20, 20)
    lay.setSpacing(12)
    return f, lay


def label(text, name=None, wrap=True):
    l = QLabel(text)
    if name:
        l.setObjectName(name)
    l.setWordWrap(wrap)
    return l


def set_status(lbl, text, tone):
    color = {"info": BLUE, "ok": TEAL, "warn": ORANGE, "stop": PURPLE, "muted": MUTED}[tone]
    lbl.setStyleSheet(f"color:{color}; font-size:14px; font-weight:600; background:transparent;")
    lbl.setText(text)


def metric_line(r):
    return (f"Clarity Score: {r['clarity']:.1f}/10 · Focus Precision: {r['precision']:.1f}/10 · "
            f"Brightness: {r['brightness_word']} ({r['brightness_val']}/255) · Colour Richness: {r['colour']:.1f}/10 · "
            f"{motion_text(r)}")


class PickButton(QPushButton):
    dropped = pyqtSignal(list)

    def __init__(self):
        super().__init__("📸   Pick videos")
        self.setObjectName("pick")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAcceptDrops(True)

    def _flag(self, on):
        self.setProperty("drag", on)
        self.style().unpolish(self)
        self.style().polish(self)

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()
            self._flag(True)

    def dragLeaveEvent(self, e):
        self._flag(False)

    def dropEvent(self, e):
        self._flag(False)
        urls = [u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()]
        if urls:
            self.dropped.emit(urls)


class Viewer(QDialog):
    """Simple built-in viewer: ← → (or mouse wheel) walk through every frame of a report."""

    def __init__(self, parent, title, frames, start):
        super().__init__(parent)
        self.setWindowTitle(f"{title} — frames")
        self.setWindowIcon(make_icon())
        self.frames, self.i = frames, start
        self.resize(1100, 780)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 16, 16, 16)
        lay.setSpacing(10)
        self.pic = QLabel()
        self.pic.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.pic.setMinimumSize(300, 200)
        self.pic.setStyleSheet(f"background:{WELL}; border-radius:14px;")
        lay.addWidget(self.pic, 1)
        self.info = QLabel()
        self.info.setWordWrap(True)
        self.info.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.info.setStyleSheet(f"color:{TEAL}; font-weight:700; font-size:14px;")
        lay.addWidget(self.info)
        row = QHBoxLayout()
        prev_b, next_b = QPushButton("◀  Previous"), QPushButton("Next  ▶")
        hint = QLabel("← → arrow keys or mouse wheel · Esc to close")
        hint.setStyleSheet(f"color:{MUTED}; font-size:12px;")
        hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        for b in (prev_b, next_b):
            b.setObjectName("nav")
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        prev_b.clicked.connect(lambda: self.step(-1))
        next_b.clicked.connect(lambda: self.step(1))
        row.addWidget(prev_b)
        row.addWidget(hint, 1)
        row.addWidget(next_b)
        lay.addLayout(row)
        self._pm = None
        self.show_frame()

    def show_frame(self):
        r = self.frames[self.i]
        self._pm = QPixmap(r["path"])
        m, s = divmod(r["time"], 60)
        self.info.setText(f"Frame {self.i + 1} of {len(self.frames)}  ·  Rank #{r['rank']}  ·  {int(m)}:{s:04.1f}\n{metric_line(r)}")
        self.fit()

    def fit(self):
        if self._pm and not self._pm.isNull():
            self.pic.setPixmap(self._pm.scaled(self.pic.size(), Qt.AspectRatioMode.KeepAspectRatio,
                                               Qt.TransformationMode.SmoothTransformation))

    def step(self, d):
        self.i = (self.i + d) % len(self.frames)
        self.show_frame()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.fit()

    def keyPressEvent(self, e):
        k = e.key()
        if k in (Qt.Key.Key_Right, Qt.Key.Key_Down, Qt.Key.Key_PageDown, Qt.Key.Key_Space):
            self.step(1)
        elif k in (Qt.Key.Key_Left, Qt.Key.Key_Up, Qt.Key.Key_PageUp):
            self.step(-1)
        elif k == Qt.Key.Key_Home:
            self.i = 0
            self.show_frame()
        elif k == Qt.Key.Key_End:
            self.i = len(self.frames) - 1
            self.show_frame()
        else:
            super().keyPressEvent(e)

    def wheelEvent(self, e):
        self.step(-1 if e.angleDelta().y() > 0 else 1)


class Tile(QFrame):
    """One frame. Click = select / unselect. Double-click = open the viewer at this frame."""

    def __init__(self, r, open_cb, save_cb, select_cb, picked):
        super().__init__()
        self.setObjectName("tile")
        self.r, self.open_cb, self.select_cb = r, open_cb, select_cb
        self.setFixedSize(226, 292)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip(r["tip"] + "\nClick to select · double-click to open · ← → in the viewer to browse")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(3)
        h, w, _ = r["thumb"].shape
        img = QImage(r["thumb"].data, w, h, 3 * w, QImage.Format.Format_RGB888).copy()
        pic = QLabel()
        pic.setFixedSize(210, 118)
        pic.setAlignment(Qt.AlignmentFlag.AlignCenter)
        pic.setPixmap(QPixmap.fromImage(img).scaled(210, 118, Qt.AspectRatioMode.KeepAspectRatio,
                                                    Qt.TransformationMode.SmoothTransformation))
        lay.addWidget(pic)
        badge = QLabel(f"Clarity {r['clarity']:.1f}", pic)
        badge.setObjectName("score")
        badge.adjustSize()
        badge.move(210 - badge.width() - 4, 4)
        dl = QPushButton("💾", pic)                              # save just this photo
        dl.setObjectName("dl")
        dl.setFixedSize(28, 26)
        dl.move(4, 4)
        dl.setCursor(Qt.CursorShape.PointingHandCursor)
        dl.setToolTip("Save this photo…")
        dl.clicked.connect(lambda: save_cb(r))
        self.badge_picked = QLabel("✔ Selected", pic)
        self.badge_picked.setObjectName("picked")
        self.badge_picked.adjustSize()
        self.badge_picked.move(4, 118 - self.badge_picked.height() - 4)
        m, s = divmod(r["time"], 60)
        cap = QLabel(f"#{r['rank']}  ·  {int(m)}:{s:04.1f}")
        cap.setStyleSheet(f"color:{TEAL}; font-weight:800; font-size:13px;")
        lay.addWidget(cap)
        for text in (f"Clarity Score: {r['clarity']:.1f}/10",
                     f"Focus Precision: {r['precision']:.1f}/10",
                     f"Brightness: {r['brightness_word']} · Colour: {r['colour']:.1f}/10"):
            l = QLabel(text)
            l.setStyleSheet(f"color:{TEXT}; font-size:12px;")
            lay.addWidget(l)
        ml = QLabel(("✅  " if r["motion_pass"] else "🟣  ") + motion_text(r))
        ml.setWordWrap(True)
        ml.setStyleSheet(f"color:{TEAL if r['motion_pass'] else PURPLE}; font-size:12px; font-weight:700;")
        lay.addWidget(ml)
        if not r["focus_ok"]:
            fl = QLabel("🟠  Below the crisp-focus minimum")
            fl.setWordWrap(True)
            fl.setStyleSheet(f"color:{ORANGE}; font-size:12px; font-weight:700;")
            lay.addWidget(fl)
        lay.addStretch(1)
        self.set_picked(picked)

    def set_picked(self, on):
        self.setProperty("picked", on)
        self.badge_picked.setVisible(on)
        self.style().unpolish(self)
        self.style().polish(self)

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            self.set_picked(self.select_cb(self.r["rank"]))

    def mouseDoubleClickEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            self.set_picked(self.select_cb(self.r["rank"]))     # the first click of the pair toggled it: undo that
            self.open_cb(self.r["rank"] - 1)


class Report(QFrame):
    """One finished video = one separate analysis report."""

    def __init__(self, win, n, total, path, results, info):
        super().__init__()
        self.setObjectName("panel")
        self.win, self.path, self.results = win, path, results
        self.picked = set()                                      # ranks of selected photos
        self.tiles = {}
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 18, 20, 20)
        lay.setSpacing(10)
        lay.addWidget(label(f"REPORT {n} OF {total}", "eyebrow"))
        lay.addWidget(label(os.path.basename(path), "big"))
        n_clear = sum(r["passed"] for r in results)
        lay.addWidget(label(f"✅  {n_clear} Clear Frame{'s' if n_clear != 1 else ''} Found", "big"))
        if len(results) > n_clear:
            note = label(f"🟠  Only {n_clear} frame{'s' if n_clear != 1 else ''} met the full standard, so the best "
                         f"{len(results)} are shown (the extra ones are marked).", "muted")
            note.setStyleSheet(f"color:{ORANGE}; font-size:13px; font-weight:600;")
            lay.addWidget(note)
        m, s = divmod(info["duration"], 60)
        sub = f"{int(m)}:{s:04.1f} video · {info['analyzed']} frames checked"
        if info["tuned"]:
            sub += f" · long video: focus bar raised to {int(round(info['focus_bar'] * 100))}% of this video's top-decile crispness, to aim for about {TARGET_PER_MINUTE} frames a minute"
        if info.get("goal") == "top20" and info["passed"] < TOP_BEST:
            sub += f" · your goal was {TOP_BEST} photos, but only {info['passed']} met the quality standard"
        if info.get("smeared"):
            sub += f" · {info['smeared']} frames with directional smear were set aside"
        if info.get("hdr") == "converted":
            sub += " · HDR video: colours converted to normal screen colours"
        elif info.get("hdr") == "unavailable":
            sub += " · 🟠 HDR video: the colour conversion wasn't possible, so colours may look different from the video"
        lay.addWidget(label(sub, "muted"))
        lay.addWidget(label(
            "What the scores mean (each out of 10):  Clarity Score = overall edge sharpness in the centre of the frame · "
            "Focus Precision = how crisp the very sharpest edges are · Brightness = light level · "
            "Colour Richness = how vivid the colours are · Motion Blur Status = Pass, or Fail with the reason if the frame has a "
            "directional smear (streaks in one direction, from the camera or subject moving). Only crisp, smear-free frames are "
            "chosen first. The outer 20% of each frame is ignored, "
            "because phone cameras focus in the middle.", "muted"))
        # ---- display toggle: instant filter, no re-analysis
        toggle_box = QWidget()
        toggle_box.setVisible(len(results) > TOP_BEST)           # nothing to filter when there are 20 or fewer
        row = QHBoxLayout(toggle_box)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        row.addWidget(label("Show:", "muted", wrap=False))
        self.seg_all = QPushButton("All Passing Frames")
        self.seg_top = QPushButton(f"Top {TOP_BEST} Best")
        for b, mode in ((self.seg_all, "all"), (self.seg_top, "top")):
            b.setObjectName("seg")
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            b.clicked.connect(lambda _=False, m=mode: self.set_mode(m))
            row.addWidget(b)
        row.addStretch(1)
        lay.addWidget(toggle_box)
        self.count_label = label("", "muted")
        lay.addWidget(self.count_label)
        srow = QHBoxLayout()
        srow.setSpacing(8)
        self.sel_all = QPushButton("Select all shown")
        self.sel_none = QPushButton("Clear selection")
        for b, fn in ((self.sel_all, self.select_all), (self.sel_none, self.clear_selection)):
            b.setObjectName("seg")
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            b.clicked.connect(lambda _=False, fn=fn: fn())
            srow.addWidget(b)
        self.sel_label = label("", "muted", wrap=False)
        srow.addWidget(self.sel_label, 1)
        lay.addLayout(srow)
        lay.addWidget(label("Click a photo to select it · double-click to open it big.", "muted"))
        grid_host = QWidget()
        self.grid = QGridLayout(grid_host)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setSpacing(10)
        for c in range(COLS):
            self.grid.setColumnStretch(c, 1)
        lay.addWidget(grid_host)
        self.shown = results
        self.set_mode("all")
        self.save = QPushButton("💾   Save all to folder")
        self.save.setObjectName("save")
        self.save.clicked.connect(self.save_all)
        self.send = QPushButton("📤   Send selected to Mai Portrait Pick")
        self.send.setObjectName("save")
        self.send.clicked.connect(self.send_to_pick)
        btn_row = QHBoxLayout()
        btn_row.setSpacing(10)
        btn_row.addWidget(self.save, 1)
        btn_row.addWidget(self.send, 1)
        lay.addLayout(btn_row)
        self.save_status = QLabel()
        self.save_status.setWordWrap(True)
        self.save_status.setMinimumHeight(22)
        lay.addWidget(self.save_status)

    def set_mode(self, mode):
        """'all' = every passing frame (default); 'top' = the best TOP_BEST by score (results are ranked best-first)."""
        self.shown = self.results if mode == "all" else self.results[:TOP_BEST]
        for b, on in ((self.seg_all, mode == "all"), (self.seg_top, mode == "top")):
            b.setProperty("active", on)
            b.style().unpolish(b)
            b.style().polish(b)
        self.count_label.setText(f"Showing {len(self.shown)} of {len(self.results)} frames")
        self.tiles = {}
        while self.grid.count():
            w = self.grid.takeAt(0).widget()
            if w:
                w.hide()
                w.deleteLater()
        for i, r in enumerate(self.shown):
            t = Tile(r, self.open_viewer, self.save_one, self.toggle_pick, r["rank"] in self.picked)
            self.tiles[r["rank"]] = t
            self.grid.addWidget(t, i // COLS, i % COLS)
        self.refresh_selection()

    def toggle_pick(self, rank):
        self.picked.symmetric_difference_update({rank})
        self.refresh_selection()
        return rank in self.picked

    def select_all(self):
        self.picked.update(r["rank"] for r in self.shown)
        for rank, t in self.tiles.items():
            t.set_picked(True)
        self.refresh_selection()

    def clear_selection(self):
        self.picked.clear()
        for t in self.tiles.values():
            t.set_picked(False)
        self.refresh_selection()

    def selected_frames(self):
        return [r for r in self.shown if r["rank"] in self.picked]

    def refresh_selection(self):
        if hasattr(self, "sel_label"):
            n = len(self.selected_frames())
            self.sel_label.setText(f"{n} selected" if n else "None selected yet")

    def open_viewer(self, index):
        Viewer(self.win, os.path.basename(self.path), self.shown, index).exec()

    def save_one(self, r):
        m, s = divmod(int(r["time"]), 60)
        default = os.path.join(self.win.last_dir, f"{clean_name(self.path)}_conjure_{r['rank']:03d}_{m}m{s:02d}s.jpg")
        dst, _ = QFileDialog.getSaveFileName(self, "Save this photo", default, "JPEG image (*.jpg)")
        if not dst:
            set_status(self.save_status, "No file chosen. Nothing was saved.", "warn")
            return
        if not dst.lower().endswith((".jpg", ".jpeg")):
            dst += ".jpg"
        try:
            shutil.copy2(r["path"], dst)
            self.win.last_dir = os.path.dirname(dst) or self.win.last_dir
            set_status(self.save_status, f"✅  Saved frame #{r['rank']} to {dst}", "ok")
        except OSError:
            set_status(self.save_status, "That place wouldn't take the file. Try another folder.", "warn")

    def flash(self, on):
        self.setProperty("flash", on)
        self.style().unpolish(self)
        self.style().polish(self)

    def send_to_pick(self):
        """Copy the SELECTED photos to a stable folder, then open Mai Portrait Pick on them."""
        chosen = self.selected_frames()
        if not chosen:
            set_status(self.save_status, "🟠  Nothing selected yet. Click the photos you want, or press “Select all shown”.", "warn")
            return
        frames = chosen[:PORTRAIT_PICK_MAX]
        folder = os.path.join(handoff_root(), f"{clean_name(self.path)}_{time.strftime('%Y%m%d_%H%M%S')}")
        n = 0
        try:
            os.makedirs(folder, exist_ok=True)
            stem = clean_name(self.path)
            for r in frames:
                m, s = divmod(int(r["time"]), 60)
                shutil.copy2(r["path"], os.path.join(folder, f"{stem}_conjure_{r['rank']:03d}_{m}m{s:02d}s.jpg"))
                n += 1
        except OSError:
            set_status(self.save_status, f"Copied {n} of {len(frames)}. The hand-off folder wouldn't take the rest.", "warn")
            return
        cut = f" (Portrait Pick takes {PORTRAIT_PICK_MAX} at most, so the best {n} were sent)" if len(chosen) > n else ""
        exe = portrait_pick_exe()
        if not exe:
            self._open_folder(folder)
            set_status(self.save_status,
                       f"🟠  Mai Portrait Pick is not built yet. {n} photos are waiting in {folder} (opened). "
                       "Build Portrait Pick, then press this button again.", "warn")
            return
        env = {k: v for k, v in os.environ.items() if not k.startswith("_PYI") and not k.startswith("_MEI")}
        try:
            flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            subprocess.Popen([exe, folder], cwd=os.path.dirname(exe), env=env, creationflags=flags, close_fds=True)
            set_status(self.save_status, f"✅  Sent {n} photos to Mai Portrait Pick{cut}.", "ok")
        except OSError:
            self._open_folder(folder)
            set_status(self.save_status, f"Could not start Mai Portrait Pick. {n} photos are waiting in {folder} (opened).", "warn")

    @staticmethod
    def _open_folder(folder):
        try:
            if sys.platform.startswith("win"):
                os.startfile(folder)
        except OSError:
            pass

    def save_all(self):
        folder = QFileDialog.getExistingDirectory(self, "Choose a folder for your photos")
        if not folder:
            set_status(self.save_status, "No folder chosen. Nothing was saved.", "warn")
            return
        stem = clean_name(self.path)
        n = 0
        try:
            for r in self.shown:                      # saves what you are looking at
                m, s = divmod(int(r["time"]), 60)
                dst = os.path.join(folder, f"{stem}_conjure_{r['rank']:03d}_{m}m{s:02d}s.jpg")
                shutil.copy2(r["path"], dst)
                n += 1
            self.win.last_dir = folder
            set_status(self.save_status, f"✅  Saved {n} photos to {folder}", "ok")
        except OSError:
            set_status(self.save_status, f"Saved {n} of {len(self.shown)}. That folder wouldn't take the rest. Try another one.", "warn")


class Window(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(f"{APP_NAME} V{APP_VERSION}")
        self.setWindowIcon(make_icon())
        self.setAcceptDrops(True)
        self.setMinimumSize(800, 600)
        avail = QApplication.primaryScreen().availableGeometry().height()
        self.resize(840, max(600, min(980, avail - 60)))
        self.files = []
        self.state = []            # per-video: waiting / working / done / problem
        self.worker = None
        self.reports = []
        self.session = None
        self.last_dir = os.path.expanduser("~")
        self.goal = "more"          # "top20" or "more" - chosen before analysis

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        outer.addWidget(self.scroll)

        body = QWidget()
        col = QVBoxLayout(body)
        col.setContentsMargins(20, 20, 20, 28)
        col.setSpacing(14)

        head = QVBoxLayout()
        head.setSpacing(4)
        head.addWidget(label("STILL IMAGE EXTRACTOR  ·  V4.5", "eyebrow"))
        head.addWidget(label(f"MAI<span style='color:{TEAL}'>·</span>FRAME<span style='color:{TEAL}'>·</span>CRAFT", "title", wrap=False))
        head.addWidget(label("🔒  Works offline and silent. Everything stays on this computer.", "local"))
        col.addLayout(head)

        # ---- 1. pick
        p1, l1 = panel()
        self.pick = PickButton()
        self.pick.clicked.connect(self.choose)
        self.pick.dropped.connect(self.set_files)
        l1.addWidget(self.pick)
        l1.addWidget(label("Video · MOV · MP4 — 1-minute 4K videos are fine  (pick several, or drag them here)", "muted"))
        self.queue = label("No videos chosen yet.", "queue")
        self.queue.setTextFormat(Qt.TextFormat.RichText)
        self.queue.setMinimumHeight(60)
        l1.addWidget(self.queue)
        grow = QHBoxLayout()
        grow.setSpacing(8)
        grow.addWidget(label("Goal:", "muted", wrap=False))
        self.goal_20 = QPushButton(f"{TOP_BEST} photos")
        self.goal_more = QPushButton("More photos")
        for b, g in ((self.goal_20, "top20"), (self.goal_more, "more")):
            b.setObjectName("seg")
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            b.clicked.connect(lambda _=False, g=g: self.set_goal(g))
            grow.addWidget(b)
        grow.addStretch(1)
        l1.addLayout(grow)
        self.goal_hint = label("", "muted")
        self.goal_hint.setMinimumHeight(34)
        l1.addWidget(self.goal_hint)
        self.set_goal("more")
        self.go = QPushButton("⚡   Find the clearest frames")
        self.go.setObjectName("go")
        self.go.setEnabled(False)
        self.go.clicked.connect(self.start)
        l1.addWidget(self.go)
        col.addWidget(p1)

        # ---- 2. progress (always visible, never moves)
        p2, l2 = panel()
        l2.addWidget(label("PROGRESS", "eyebrow"))
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.setTextVisible(False)
        l2.addWidget(self.bar)
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.status.setMinimumHeight(38)
        set_status(self.status, "Ready when you are. Pick one or more videos to begin.", "muted")
        l2.addWidget(self.status)
        self.stop = QPushButton("🛑   Stop analysis")
        self.stop.setObjectName("stop")
        self.stop.setEnabled(False)
        self.stop.clicked.connect(self.request_stop)
        l2.addWidget(self.stop)
        col.addWidget(p2)

        # ---- 3. reports (one per video)
        self.reports_box = QVBoxLayout()
        self.reports_box.setSpacing(14)
        self.placeholder, lp = panel()
        lp.addWidget(label("REPORTS", "eyebrow"))
        lp.addWidget(label("One separate report per video will appear here.", "big"))
        self.reports_box.addWidget(self.placeholder)
        col.addLayout(self.reports_box)
        col.addStretch(1)

        holder = QWidget()
        centre = QHBoxLayout(holder)
        centre.setContentsMargins(0, 0, 0, 0)
        centre.addStretch(1)
        body.setMaximumWidth(900)
        centre.addWidget(body, 100)
        centre.addStretch(1)
        self.scroll.setWidget(holder)

        # on-screen "Analysis Finished" message (in-window, silent, click to dismiss)
        self.toast = QFrame(self)
        self.toast.setObjectName("toast")
        tl = QVBoxLayout(self.toast)
        tl.setContentsMargins(34, 24, 34, 24)
        t1 = QLabel("✅ Analysis Finished")
        t1.setStyleSheet(f"color:{TEXT}; font-size:26px; font-weight:800;")
        t1.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.toast_sub = QLabel("")
        self.toast_sub.setStyleSheet(f"color:{TEAL}; font-size:14px; font-weight:600;")
        self.toast_sub.setAlignment(Qt.AlignmentFlag.AlignCenter)
        tl.addWidget(t1)
        tl.addWidget(self.toast_sub)
        self.toast.hide()
        self.toast.mousePressEvent = lambda e: self.toast.hide()
        self.toast_timer = QTimer(self)
        self.toast_timer.setSingleShot(True)
        self.toast_timer.timeout.connect(self.toast.hide)

    def set_goal(self, goal):
        if self.busy():
            return
        self.goal = goal
        for b, on in ((self.goal_20, goal == "top20"), (self.goal_more, goal == "more")):
            b.setProperty("active", on)
            b.style().unpolish(b)
            b.style().polish(b)
        self.goal_hint.setText(
            f"The {TOP_BEST} clearest frames, spread across the whole video." if goal == "top20"
            else "Every frame that passes the quality checks, one per moment. You can still switch to Top "
                 f"{TOP_BEST} on each report.")

    # ---- queue
    def paint_queue(self):
        if not self.files:
            self.queue.setText("No videos chosen yet.")
            return
        icon = {"waiting": ("⏳", MUTED, "waiting"), "working": ("⚡", BLUE, "analyzing…"),
                "done": ("✅", TEAL, "done"), "problem": ("🟣", PURPLE, "couldn't read this one")}
        rows = []
        for f, s in zip(self.files, self.state):
            sym, colr, word = icon[s]
            rows.append(f"<span style='color:{colr}'>{sym} {os.path.basename(f)} — {word}</span>")
        self.queue.setText("<br>".join(rows))
        self.queue.setMinimumHeight(min(260, 40 + 20 * len(rows)))

    # ---- file handling
    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        urls = [u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()]
        if urls:
            self.set_files(urls)

    def busy(self):
        return bool(self.worker and self.worker.isRunning())

    def choose(self):
        if self.busy():
            return
        paths, _ = QFileDialog.getOpenFileNames(self, "Pick videos", "",
                                                "Video (*.mov *.mp4 *.m4v *.avi *.mkv *.webm *.3gp);;All files (*)")
        if paths:
            self.set_files(paths)

    def set_files(self, paths):
        if self.busy():
            return
        ok, audio, missing = [], 0, 0
        for p in paths:
            ext = os.path.splitext(p)[1].lower()
            if ext in AUDIO_EXT:
                audio += 1
            elif os.path.isfile(p):
                ok.append(p)
            else:
                missing += 1
        self.files = ok
        self.state = ["waiting"] * len(ok)
        self.paint_queue()
        self.pick.setProperty("has", bool(ok))
        self.pick.style().unpolish(self.pick)
        self.pick.style().polish(self.pick)
        self.pick.setText(f"✅   {len(ok)} video{'s' if len(ok) != 1 else ''} chosen" if ok else "📸   Pick videos")
        self.go.setEnabled(bool(ok))
        self.bar.setValue(0)
        notes = []
        if audio:
            notes.append(f"{audio} audio-only file{'s were' if audio != 1 else ' was'} skipped (no pictures in audio)")
        if missing:
            notes.append(f"{missing} file{'s' if missing != 1 else ''} couldn't be found")
        if ok:
            set_status(self.status, "Press the green button when ready." + (" · " + " · ".join(notes) if notes else ""),
                       "warn" if notes else "info")
        else:
            set_status(self.status, "No video files found. " + " · ".join(notes) if notes else "No video files found.", "warn")

    # ---- running
    def start(self):
        if not self.files or self.busy():
            return
        self._cleanup_session()
        self.session = tempfile.mkdtemp(prefix="ConjurePhotos_Session_")
        self._clear_reports()
        self.state = ["waiting"] * len(self.files)
        self.paint_queue()
        self.go.setEnabled(False)
        self.pick.setEnabled(False)
        self.goal_20.setEnabled(False)
        self.goal_more.setEnabled(False)
        self.stop.setEnabled(True)
        self.bar.setValue(0)
        set_status(self.status, "Reading file…", "info")
        self.worker = Worker(list(self.files), self.session, self.goal)
        self.worker.video_started.connect(self.on_started)
        self.worker.progress.connect(self.on_progress)
        self.worker.video_done.connect(self.on_done)
        self.worker.video_failed.connect(self.on_failed)
        self.worker.finished_batch.connect(self.on_batch_end)
        self.worker.start()

    def request_stop(self):
        if self.busy():
            self.worker.requestInterruption()
            self.stop.setEnabled(False)
            set_status(self.status, "Stopping…", "stop")

    def on_started(self, i):
        self.state[i] = "working"
        self.paint_queue()

    def on_progress(self, i, frac, msg):
        n = len(self.files)
        self.bar.setValue(int((i + frac) / n * 1000))
        if self.stop.isEnabled():
            set_status(self.status, f"Video {i + 1}/{n} · {msg}", "info")

    def on_done(self, i, results, info):
        self.state[i] = "done"
        self.paint_queue()
        if self.placeholder is not None:
            self.placeholder.hide()
            self.reports_box.removeWidget(self.placeholder)
            self.placeholder.deleteLater()
            self.placeholder = None
        rep = Report(self, i + 1, len(self.files), self.files[i], results, info)
        self.reports.append(rep)
        self.reports_box.addWidget(rep)

    def on_failed(self, i, msg):
        self.state[i] = "problem"
        self.paint_queue()
        card, lc = panel()
        lc.addWidget(label(f"REPORT {i + 1} OF {len(self.files)}", "eyebrow"))
        lc.addWidget(label(os.path.basename(self.files[i]), "big"))
        warn = QLabel("🟣  " + msg)
        warn.setWordWrap(True)
        set_status(warn, "🟣  " + msg, "stop")
        lc.addWidget(warn)
        if self.placeholder is not None:
            self.placeholder.hide()
            self.reports_box.removeWidget(self.placeholder)
            self.placeholder.deleteLater()
            self.placeholder = None
        self.reports_box.addWidget(card)

    def on_batch_end(self, stopped):
        self.stop.setEnabled(False)
        self.pick.setEnabled(True)
        self.goal_20.setEnabled(True)
        self.goal_more.setEnabled(True)
        self.go.setEnabled(bool(self.files))
        done = sum(s == "done" for s in self.state)
        if stopped:
            for k, s in enumerate(self.state):
                if s == "working":
                    self.state[k] = "waiting"
            self.paint_queue()
            self.bar.setValue(0)
            set_status(self.status, f"Stopped. {done} finished report{'s' if done != 1 else ''} kept. "
                                    "Press the green button to run it again.", "stop")
            return
        self.bar.setValue(1000)
        set_status(self.status, "✅  Done!", "ok")
        self.show_toast(done)
        if self.reports:
            QTimer.singleShot(80, lambda: self.scroll.verticalScrollBar().setValue(
                max(0, self.reports[0].mapTo(self.scroll.widget(), self.reports[0].rect().topLeft()).y() - 12)))
            self.reports[0].flash(True)
            QTimer.singleShot(1300, lambda: self.reports[0].flash(False))

    # ---- on-screen message (no sound)
    def show_toast(self, done):
        self.toast_sub.setText(f"{done} report{'s' if done != 1 else ''} ready · click to dismiss")
        self.toast.adjustSize()
        self.place_toast()
        self.toast.show()
        self.toast.raise_()
        self.toast_timer.start(5000)

    def place_toast(self):
        self.toast.move((self.width() - self.toast.width()) // 2, 28)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if self.toast.isVisible():
            self.place_toast()

    # ---- housekeeping
    def _clear_reports(self):
        for rep in self.reports:
            rep.hide()
            self.reports_box.removeWidget(rep)
            rep.deleteLater()
        self.reports = []
        while self.reports_box.count():
            w = self.reports_box.takeAt(0).widget()
            if w:
                w.hide()
                w.deleteLater()
        self.placeholder, lp = panel()
        lp.addWidget(label("REPORTS", "eyebrow"))
        lp.addWidget(label("Working… your reports will appear here one by one.", "big"))
        self.reports_box.addWidget(self.placeholder)

    def _cleanup_session(self):
        if self.session:
            shutil.rmtree(self.session, ignore_errors=True)
            self.session = None

    def closeEvent(self, e):
        if self.busy():
            self.worker.requestInterruption()
            self.worker.wait(3000)
        self._cleanup_session()
        super().closeEvent(e)


def main():
    if sys.platform.startswith("win"):
        try:   # own taskbar identity: pinned shortcut keeps the Conjure icon instead of a generic one
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("MaiAtmo.ConjurePhotos.V4")
        except Exception:
            pass
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    app.setStyleSheet(STYLE)
    app.setWindowIcon(make_icon())
    w = Window()
    w.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
