"""Deterministic OCR evaluation/regression sample generator.

Creates real raster images (clear print, low resolution, skewed scan, handwritten
style note, bordered table, borderless table) used by the OCR benchmark and
regression tests. Run directly to regenerate the files under
``backend/tests/samples/ocr``.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

FONT_DIR = Path(r"C:\Windows\Fonts")
SAMPLES_DIR = Path(__file__).resolve().parent / "samples" / "ocr"


def _font(names: tuple[str, ...], size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for name in names:
        path = FONT_DIR / name
        if path.exists():
            return ImageFont.truetype(str(path), size)
    try:
        return ImageFont.load_default(size=size)
    except TypeError:  # pragma: no cover
        return ImageFont.load_default()


def _sans(size: int):
    return _font(("arial.ttf", "DejaVuSans.ttf"), size)


def _bold(size: int):
    return _font(("arialbd.ttf", "DejaVuSans-Bold.ttf"), size)


def _hand(size: int):
    return _font(("Inkfree.ttf", "segoepr.ttf", "BRADHITC.TTF"), size)


def clear_printed(dest: Path) -> Path:
    img = Image.new("RGB", (1400, 520), "white")
    draw = ImageDraw.Draw(img)
    draw.text((64, 44), "Quarterly Operations Report", fill="black", font=_bold(48))
    lines = [
        "The field team resolved every support ticket on time.",
        "Invoices are processed locally and securely.",
        "Total revenue reached 125000 in 2025.",
    ]
    for i, line in enumerate(lines):
        draw.text((64, 150 + i * 92), line, fill="black", font=_sans(38))
    path = dest / "clear_printed.png"
    img.save(path)
    return path


def low_resolution(dest: Path) -> Path:
    """Small, low-resolution copy of a printed notice (real detail loss)."""
    big = Image.new("RGB", (1400, 480), "white")
    draw = ImageDraw.Draw(big)
    draw.text((50, 36), "INVOICE NOTICE", fill="black", font=_bold(68))
    draw.text((50, 160), "Payment is due within 30 days.", fill="black", font=_sans(58))
    draw.text((50, 270), "Account number 0042-7781.", fill="black", font=_sans(58))
    small = big.resize((560, 192), Image.Resampling.LANCZOS)
    # Mild JPEG blur characteristic of low-quality phone/screenshot uploads.
    out = small.filter(ImageFilter.GaussianBlur(radius=0.4))
    path = dest / "low_resolution.jpg"
    out.save(path, "JPEG", quality=72)
    return path


def skewed_document(dest: Path) -> Path:
    """Printed page scanned at a 9 degree skew with light paper noise."""
    base = Image.new("RGB", (1500, 760), (252, 251, 248))
    draw = ImageDraw.Draw(base)
    draw.text((90, 70), "Customer Service Summary", fill=(20, 20, 20), font=_bold(50))
    lines = [
        "The support desk answered 420 calls this week.",
        "Average response time was 2 minutes.",
        "All urgent tickets were closed by Friday.",
    ]
    for i, line in enumerate(lines):
        draw.text((90, 190 + i * 105), line, fill=(20, 20, 20), font=_sans(40))
    rotated = base.rotate(-9.0, resample=Image.Resampling.BICUBIC, expand=True, fillcolor=(252, 251, 248))
    rng = np.random.default_rng(20261225)
    arr = np.asarray(rotated).astype(np.float32)
    arr += rng.normal(0, 2.0, arr.shape)
    out = Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8))
    path = dest / "skewed_document.jpg"
    out.save(path, "JPEG", quality=88)
    return path


def handwritten_note(dest: Path) -> Path:
    """Handwritten-style note rendered with an installed handwriting font and
    per-line wobble/noise. It is a reproducible stand-in for a pen-and-paper
    scan, not a substitute for evaluating the user's real handwriting."""
    img = Image.new("RGB", (1500, 680), (250, 248, 240))
    lines = [
        ("Please review the attached invoice.", 42, -2.0),
        ("Payment is due on Friday.", 44, 1.4),
        ("Call me if you have any questions.", 42, -1.1),
    ]
    y = 90
    for text, size, angle in lines:
        layer = Image.new("RGBA", (1350, 150), (255, 255, 255, 0))
        d = ImageDraw.Draw(layer)
        font = _hand(size)
        # Small baseline jitter for a less mechanical look.
        x = 70
        for word in text.split(" "):
            dy = int((ord(word[0]) % 7) - 3)
            d.text((x, 35 + dy), word, fill=(25, 35, 95, 255), font=font)
            x += int(d.textlength(word + " ", font=font))
        layer = layer.rotate(angle, resample=Image.Resampling.BICUBIC, expand=False)
        img.paste(layer, (40, y), layer)
        y += 185
    rng = np.random.default_rng(20261226)
    arr = np.asarray(img).astype(np.float32)
    arr += rng.normal(0, 2.5, arr.shape)
    out = Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8)).filter(ImageFilter.GaussianBlur(0.25))
    path = dest / "handwritten_note.png"
    out.save(path)
    return path


TABLE_ROWS = [
    ["Employee", "Department", "Start Date", "Salary"],
    ["E1024", "Finance", "2024-03-15", "5200"],
    ["E2057", "Operations", "2023-11-02", "4750"],
    ["E3188", "Engineering", "2025-01-20", "6100"],
]

BORDERLESS_ROWS = [
    ["Product", "Units", "Unit Price", "Revenue"],
    ["Laptop Pro", "12", "1200", "14400"],
    ["Office Chair", "25", "180", "4500"],
    ["Desk Lamp", "40", "35", "1400"],
]


def bordered_table(dest: Path) -> Path:
    img = Image.new("RGB", (1500, 620), "white")
    draw = ImageDraw.Draw(img)
    x0, y0 = 50, 60
    widths = [300, 420, 360, 300]
    row_h = 105
    xs = [x0]
    for w in widths:
        xs.append(xs[-1] + w)
    ys = [y0 + i * row_h for i in range(len(TABLE_ROWS) + 1)]
    for y in ys:
        draw.line([(xs[0], y), (xs[-1], y)], fill="black", width=4)
    for x in xs:
        draw.line([(x, ys[0]), (x, ys[-1])], fill="black", width=4)
    for r, row in enumerate(TABLE_ROWS):
        for c, value in enumerate(row):
            font = _bold(36) if r == 0 else _sans(36)
            draw.text((xs[c] + 20, ys[r] + 30), value, fill="black", font=font)
    path = dest / "bordered_table.png"
    img.save(path)
    return path


def borderless_table(dest: Path) -> Path:
    img = Image.new("RGB", (1450, 560), "white")
    draw = ImageDraw.Draw(img)
    xs = [50, 520, 820, 1110]
    y0, row_h = 60, 100
    for r, row in enumerate(BORDERLESS_ROWS):
        for c, value in enumerate(row):
            font = _bold(36) if r == 0 else _sans(36)
            draw.text((xs[c], y0 + r * row_h), value, fill="black", font=font)
    path = dest / "borderless_table.png"
    img.save(path)
    return path


def build_samples(dest: Path = SAMPLES_DIR) -> dict[str, Path]:
    dest.mkdir(parents=True, exist_ok=True)
    return {
        "clear_printed": clear_printed(dest),
        "low_resolution": low_resolution(dest),
        "skewed_document": skewed_document(dest),
        "handwritten_note": handwritten_note(dest),
        "bordered_table": bordered_table(dest),
        "borderless_table": borderless_table(dest),
    }


if __name__ == "__main__":
    for key, path in build_samples().items():
        print(f"{key}: {path}")
