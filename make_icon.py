"""Builds conjure_icon.ico (16/32/48/256 px) - alchemy book with sparkles.
Needs only opencv + numpy. Run automatically by build.bat when the .ico is missing."""
import struct
import sys

import cv2
import numpy as np

S = 1024                       # drawn big, then shrunk smoothly to each icon size
K = S / 512.0


def col(h):
    h = h.lstrip("#")
    r, g, b = (int(h[i:i + 2], 16) for i in (0, 2, 4))
    return (b, g, r, 255)


def poly(img, pts, color):
    cv2.fillPoly(img, [np.array([[x * K, y * K] for x, y in pts], np.int32)], color, cv2.LINE_AA)


def star(img, cx, cy, r, color):
    k = r * 0.28
    poly(img, [(cx, cy - r), (cx + k, cy - k), (cx + r, cy), (cx + k, cy + k),
               (cx, cy + r), (cx - k, cy + k), (cx - r, cy), (cx - k, cy - k)], color)


def draw():
    img = np.zeros((S, S, 4), np.uint8)
    c = (int(256 * K), int(256 * K))
    cv2.circle(img, c, int(252 * K), col("#16181d"), -1, cv2.LINE_AA)
    cv2.circle(img, c, int(252 * K), col("#2a2d35"), int(8 * K), cv2.LINE_AA)
    poly(img, [(120, 170), (256, 200), (392, 170), (392, 380), (256, 410), (120, 380)], col("#5fd4c4"))   # cover
    poly(img, [(138, 188), (256, 216), (374, 188), (374, 362), (256, 392), (138, 362)], col("#b18cff"))   # pages
    poly(img, [(251, 216), (261, 216), (261, 392), (251, 392)], col("#0e0f12"))                           # spine
    star(img, 256, 118, 70, col("#ffffff"))
    star(img, 382, 100, 34, col("#ffb07a"))
    star(img, 138, 110, 28, col("#8cc8ff"))
    return img


def main(out="conjure_icon.ico"):
    big = draw()
    sizes = (16, 32, 48, 256)
    blobs = []
    for n in sizes:
        small = cv2.resize(big, (n, n), interpolation=cv2.INTER_AREA)
        ok, buf = cv2.imencode(".png", small)
        if not ok:
            raise RuntimeError("PNG encode failed")
        blobs.append(buf.tobytes())
    head = struct.pack("<HHH", 0, 1, len(sizes))
    offset = 6 + 16 * len(sizes)
    entries = b""
    for n, b in zip(sizes, blobs):
        entries += struct.pack("<BBBBHHII", 0 if n == 256 else n, 0 if n == 256 else n, 0, 0, 1, 32, len(b), offset)
        offset += len(b)
    with open(out, "wb") as f:
        f.write(head + entries + b"".join(blobs))
    print("wrote", out, sizes)


if __name__ == "__main__":
    try:
        main(sys.argv[1] if len(sys.argv) > 1 else "conjure_icon.ico")
    except Exception as e:
        print("icon failed:", e)
        sys.exit(1)
