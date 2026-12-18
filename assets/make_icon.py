#!/usr/bin/env python3
"""Generate the MediaSip icon set (development-time helper).

Run with Pillow installed: ``python3 assets/make_icon.py``.
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter

ROOT = Path(__file__).resolve().parent
SIZE = 2048
WHITE = (247, 251, 255, 255)


def _mix(c1: tuple[int, int, int], c2: tuple[int, int, int], t: float) -> tuple[int, int, int]:
    return tuple(round(a + (b - a) * t) for a, b in zip(c1, c2))  # type: ignore[return-value]


def _background() -> Image.Image:
    small = 512
    stops = [
        (0.00, (7, 16, 30)),
        (0.52, (12, 38, 55)),
        (1.00, (13, 138, 125)),
    ]
    pixels = Image.new("RGB", (small, small))
    put = pixels.putpixel
    for y in range(small):
        for x in range(small):
            t = (x + y) / (2 * (small - 1))
            for index in range(len(stops) - 1):
                a_t, a_c = stops[index]
                b_t, b_c = stops[index + 1]
                if a_t <= t <= b_t:
                    local = (t - a_t) / (b_t - a_t)
                    put((x, y), _mix(a_c, b_c, local))
                    break
    return pixels.resize((SIZE, SIZE), Image.Resampling.BICUBIC).convert("RGBA")


def _glow(layer: Image.Image, box: tuple[int, int, int, int], colour: tuple[int, int, int, int], blur: int) -> None:
    spot = Image.new("RGBA", layer.size, (0, 0, 0, 0))
    ImageDraw.Draw(spot).ellipse(box, fill=colour)
    layer.alpha_composite(spot.filter(ImageFilter.GaussianBlur(blur)))


def _shadow_of(layer: Image.Image, blur: int, opacity: int, offset: tuple[int, int]) -> Image.Image:
    alpha = layer.getchannel("A")
    shifted = ImageChops.offset(alpha, offset[0], offset[1])
    shifted = shifted.filter(ImageFilter.GaussianBlur(blur))
    shifted = shifted.point(lambda value: int(value * opacity / 255))
    shadow = Image.new("RGBA", layer.size, (0, 0, 0, 0))
    shadow.putalpha(shifted)
    return shadow


def build_icon() -> Image.Image:
    canvas = _background()

    # Soft colour glows behind the glyph.
    glow_layer = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
    _glow(glow_layer, (1090, -330, 2350, 930), (56, 227, 200, 120), 180)
    _glow(glow_layer, (-420, 1180, 900, 2380), (255, 126, 88, 80), 200)
    canvas.alpha_composite(glow_layer)

    # Subtle inner rim.
    ImageDraw.Draw(canvas).rounded_rectangle(
        (62, 62, SIZE - 62, SIZE - 62),
        radius=430,
        outline=(255, 255, 255, 42),
        width=8,
    )

    glyph = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
    draw = ImageDraw.Draw(glyph)

    # Download arrow shaft.
    draw.rounded_rectangle((919, 468, 1129, 1124), radius=105, fill=WHITE)

    # Arrow head, with rounded outer tips.
    arrow_points = [(760, 978), (1024, 1250), (1288, 978)]
    draw.line(arrow_points, fill=WHITE, width=170, joint="curve")
    for cx, cy in ((760, 978), (1288, 978)):
        draw.ellipse((cx - 85, cy - 85, cx + 85, cy + 85), fill=WHITE)

    # Open tray: bottom part of a rounded rectangle plus rounded cut ends.
    tray_layer = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
    tray_draw = ImageDraw.Draw(tray_layer)
    tray_draw.rounded_rectangle(
        (590, 1240, 1458, 1710),
        radius=160,
        outline=WHITE,
        width=110,
    )
    clip = Image.new("L", (SIZE, SIZE), 0)
    ImageDraw.Draw(clip).rectangle((500, 1432, 1600, 1800), fill=255)
    tray_layer.putalpha(
        ImageChops.multiply(tray_layer.getchannel("A"), clip)
    )
    tray_draw = ImageDraw.Draw(tray_layer, "RGBA")
    for cx, cy in ((645, 1434), (1403, 1434)):
        tray_draw.ellipse((cx - 55, cy - 55, cx + 55, cy + 55), fill=WHITE)
    glyph.alpha_composite(tray_layer)

    # Coral play badge in the upper-right corner.
    badge = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
    badge_draw = ImageDraw.Draw(badge)
    badge_draw.ellipse((1312, 330, 1668, 686), fill=(255, 122, 89, 255))
    badge_draw.ellipse((1338, 356, 1642, 660), outline=(255, 255, 255, 42), width=6)
    badge_draw.polygon(
        [(1446, 428), (1446, 588), (1582, 508)],
        fill=WHITE,
    )

    canvas.alpha_composite(_shadow_of(glyph, 42, 140, (0, 30)))
    canvas.alpha_composite(glyph)
    canvas.alpha_composite(_shadow_of(badge, 28, 110, (0, 18)))
    canvas.alpha_composite(badge)

    # Rounded-square app icon mask.
    mask = Image.new("L", (SIZE, SIZE), 0)
    ImageDraw.Draw(mask).rounded_rectangle(
        (0, 0, SIZE - 1, SIZE - 1),
        radius=470,
        fill=255,
    )
    canvas.putalpha(mask)
    return canvas


def main() -> None:
    master = build_icon()
    master.resize((1024, 1024), Image.Resampling.LANCZOS).save(ROOT / "_master_1024.png")
    for size in (512, 256, 128, 64, 48, 32):
        master.resize((size, size), Image.Resampling.LANCZOS).save(
            ROOT / f"mediasip-{size}.png"
        )
    master.resize((512, 512), Image.Resampling.LANCZOS).save(ROOT / "mediasip.png")
    master.resize((256, 256), Image.Resampling.LANCZOS).save(ROOT / "mediasip-256.png")
    master.resize((256, 256), Image.Resampling.LANCZOS).save(
        ROOT / "mediasip.ico",
        format="ICO",
        sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
    )
    (ROOT / "_master_1024.png").unlink(missing_ok=True)
    print("Wrote icon files to", ROOT)


if __name__ == "__main__":
    main()
