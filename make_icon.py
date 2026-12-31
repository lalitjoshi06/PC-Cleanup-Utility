"""Generate a crisp, modern application icon (ICO + PNG) for CleanUp! Modern.

Draws at 1024x1024 with supersampling then downscales with LANCZOS for clean edges.
Design: rounded dark-slate tile with blue->teal gradient accent, a stylised broom sweeping
sparkles - a clean nod to Steven R. Gould's classic CleanUp! broom icon, modernised.
"""

from __future__ import annotations

from pathlib import Path
from PIL import Image, ImageDraw


def make_gradient_tile(size: int) -> Image.Image:
    s = size * 4
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    # Rounded square mask
    margin = int(s * 0.045)
    radius = int(s * 0.22)
    mask = Image.new("L", (s, s), 0)
    md = ImageDraw.Draw(mask)
    md.rounded_rectangle((margin, margin, s - margin, s - margin), radius=radius, fill=255)

    # Vertical-diagonal gradient background: deep navy -> royal blue
    grad = Image.new("RGBA", (s, s))
    px = grad.load()
    c_top = (15, 23, 42)     # #0f172a
    c_bot = (30, 58, 138)    # #1e3a8a
    for y in range(s):
        t = y / s
        r = int(c_top[0] + (c_bot[0] - c_top[0]) * t)
        g = int(c_top[1] + (c_bot[1] - c_top[1]) * t)
        b = int(c_top[2] + (c_bot[2] - c_top[2]) * t)
        for x in range(s):
            px[x, y] = (r, g, b, 255)
    img.paste(grad, (0, 0), mask)

    draw = ImageDraw.Draw(img)

    # Subtle inner ring highlight
    draw.rounded_rectangle(
        (margin + 10, margin + 10, s - margin - 10, s - margin - 10),
        radius=radius - 8, outline=(96, 165, 250, 70), width=8,
    )

    # Stylised broom:
    # Handle angled from upper-left toward lower-right
    hx1, hy1 = int(s * 0.31), int(s * 0.17)
    hx2, hy2 = int(s * 0.55), int(s * 0.53)
    hw = int(s * 0.075)
    # Draw thick rounded handle via line + circles at ends
    draw.line((hx1, hy1, hx2, hy2), fill=(248, 250, 252, 255), width=hw)
    r = hw // 2
    draw.ellipse((hx1 - r, hy1 - r, hx1 + r, hy1 + r), fill=(248, 250, 252, 255))

    # Broom ferrule (teal band)
    ferrule_poly = [
        (int(s * 0.44), int(s * 0.49)),
        (int(s * 0.56), int(s * 0.37)),
        (int(s * 0.66), int(s * 0.47)),
        (int(s * 0.54), int(s * 0.59)),
    ]
    draw.polygon(ferrule_poly, fill=(20, 184, 166, 255))

    # Bristles fan (golden-amber to bright yellow)
    bristle_poly = [
        (int(s * 0.54), int(s * 0.59)),
        (int(s * 0.66), int(s * 0.47)),
        (int(s * 0.87), int(s * 0.68)),
        (int(s * 0.85), int(s * 0.83)),
        (int(s * 0.71), int(s * 0.87)),
    ]
    draw.polygon(bristle_poly, fill=(250, 204, 21, 255))
    # Bristle texture lines
    line_col = (202, 138, 4, 200)
    for frac in (0.2, 0.4, 0.6, 0.8):
        # interpolate along top edge of bristles
        tx = (0.66 + (0.87 - 0.66) * frac) * s
        ty = (0.47 + (0.68 - 0.47) * frac) * s
        bx = (0.71 + (0.85 - 0.71) * (frac * 1.05)) * s
        by = (0.87 + (0.83 - 0.87) * frac) * s
        draw.line((tx, ty, bx, by), fill=line_col, width=int(s * 0.008))

    # Sparkles (clean 4-point stars in cyan/white)
    def star(cx, cy, rad, color):
        pts = []
        for i in range(8):
            import math
            ang = math.pi / 4 * i - math.pi / 2
            rr = rad if i % 2 == 0 else rad * 0.32
            pts.append((cx + rr * math.cos(ang), cy + rr * math.sin(ang)))
        draw.polygon(pts, fill=color)

    star(int(s * 0.74), int(s * 0.24), int(s * 0.085), (56, 189, 248, 255))
    star(int(s * 0.22), int(s * 0.68), int(s * 0.065), (94, 234, 212, 255))
    star(int(s * 0.27), int(s * 0.83), int(s * 0.04), (186, 230, 253, 255))

    return img.resize((size, size), Image.Resampling.LANCZOS)


def main():
    out_dir = Path(__file__).resolve().parent / "assets"
    out_dir.mkdir(parents=True, exist_ok=True)

    master = make_gradient_tile(256)
    master.save(out_dir / "icon.png")
    master.resize((512, 512), Image.Resampling.LANCZOS).save(out_dir / "icon_512.png")

    sizes = [(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]
    master.save(out_dir / "icon.ico", format="ICO", sizes=sizes)
    print("Saved icon.ico and icon.png to", out_dir)


if __name__ == "__main__":
    main()
