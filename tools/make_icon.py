#!/usr/bin/env python3
"""Regenerate package/CONTROL/icon.png (ADM requires a 90x90 PNG).

Needs Pillow:  python -m pip install pillow
The generated icon is committed, so builds do not need Pillow.
"""

from pathlib import Path

from PIL import Image, ImageDraw

SIZE = 90
SCALE = 4  # draw large, then downsample for smooth edges
OUT = Path(__file__).resolve().parent.parent / "package" / "CONTROL" / "icon.png"


def main() -> None:
    s = SIZE * SCALE
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((0, 0, s - 1, s - 1), radius=18 * SCALE, fill=(36, 41, 51, 255))
    # A 3x3 dot grid; the bright dots form a "T" shape.
    bright = {(1, 0), (1, 1), (1, 2), (2, 1)}
    step, r = 22 * SCALE, 8 * SCALE
    origin = s // 2 - step
    for row in range(3):
        for col in range(3):
            cx, cy = origin + col * step, origin + row * step
            color = (255, 255, 255, 255) if (row, col) in bright else (255, 255, 255, 70)
            d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=color)
    img = img.resize((SIZE, SIZE), Image.LANCZOS)
    img.save(OUT, optimize=True)
    print(f"wrote {OUT}")


if __name__ == "__main__":
    main()
