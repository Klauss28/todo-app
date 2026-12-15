"""Draw the app icons (synthwave sun + check mark) as PNG files, standard library only.

Run:  .venv\\Scripts\\python.exe scripts\\make_icons.py
Writes todo_server/static/icon-192.png, icon-512.png and apple-touch-icon.png (180 px).
The artwork stays inside the central 80 % so Android can crop it to any shape ("maskable").
"""
import math
import struct
import zlib
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "todo_server" / "static"
SS = 4  # supersampling per axis, for smooth edges


def hexrgb(h):
    return tuple(int(h[i:i + 2], 16) for i in (1, 3, 5))


def mix(a, b, t):
    return tuple(a[i] + (b[i] - a[i]) * t for i in range(3))


BG_TOP, BG_BOT = hexrgb("#1a1336"), hexrgb("#3b1a63")
SUN_TOP, SUN_BOT = hexrgb("#ffe680"), hexrgb("#ff4fd8")
CHECK = hexrgb("#ffffff")
GLOW = hexrgb("#3ef0ff")

CX, CY, R = 0.5, 0.5, 0.31           # sun
CHECK_PTS = [(0.335, 0.50), (0.455, 0.625), (0.675, 0.385)]
CHECK_W = 0.052                       # half stroke width


def seg_dist(px, py, ax, ay, bx, by):
    dx, dy = bx - ax, by - ay
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / (dx * dx + dy * dy)))
    return math.hypot(px - ax - t * dx, py - ay - t * dy)


def color_at(x, y):
    """x, y in 0..1. Returns an RGB tuple of floats."""
    c = mix(BG_TOP, BG_BOT, y)
    d = math.hypot(x - CX, y - CY)
    # soft halo around the sun
    if d > R:
        c = mix(c, SUN_BOT, max(0.0, 0.35 * (1 - (d - R) / 0.12)) if d < R + 0.12 else 0.0)
    else:
        # sun with synthwave stripes in its lower half (gaps grow towards the bottom)
        rel = (y - (CY - R)) / (2 * R)
        stripe = False
        if y > CY + 0.02:
            k = (y - CY) / R                       # 0..1 down the lower half
            period = 0.075
            gap = 0.012 + 0.03 * k
            stripe = ((y - CY) % period) < gap
        if not stripe:
            c = mix(SUN_TOP, SUN_BOT, rel)
    # check mark with a cyan glow
    dist = min(seg_dist(x, y, *CHECK_PTS[0], *CHECK_PTS[1]), seg_dist(x, y, *CHECK_PTS[1], *CHECK_PTS[2]))
    if dist < CHECK_W:
        c = CHECK
    elif dist < CHECK_W + 0.03:
        c = mix(c, GLOW, 0.55 * (1 - (dist - CHECK_W) / 0.03))
    return c


def render(size):
    rows = []
    n = SS * SS
    for j in range(size):
        row = bytearray([0])  # filter type 0
        for i in range(size):
            acc = [0.0, 0.0, 0.0]
            for sj in range(SS):
                for si in range(SS):
                    c = color_at((i + (si + 0.5) / SS) / size, (j + (sj + 0.5) / SS) / size)
                    acc[0] += c[0]; acc[1] += c[1]; acc[2] += c[2]
            row += bytes(max(0, min(255, round(v / n))) for v in acc)
        rows.append(bytes(row))
    raw = b"".join(rows)

    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0)  # 8-bit RGB
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b"")


if __name__ == "__main__":
    for name, size in (("icon-192.png", 192), ("apple-touch-icon.png", 180), ("icon-512.png", 512)):
        (OUT / name).write_bytes(render(size))
        print("wrote", OUT / name)
