"""Deterministic OCR evaluation/regression sample generator.

Creates real raster images (clear print, low resolution, skewed scan, handwritten
style note, bordered table, borderless table) used by the OCR benchmark and
regression tests. Run directly to regenerate the files under
``backend/tests/samples/ocr``.
"""
from __future__ import annotations

from pathlib import Path

import cv2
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


def perspective_document(dest: Path) -> Path:
    """Printed page photographed at an angle on a dark background.

    The flat page is perspective-warped onto a quadrilateral so page-boundary
    detection and perspective correction can be evaluated deterministically.
    """
    page = Image.new("RGB", (1200, 850), "white")
    pd = ImageDraw.Draw(page)
    pd.text((90, 70), "DAILY ELECTRICAL REPORT", fill=(10, 10, 10), font=_bold(54))
    lines = [
        "Record No. EL-2024-018    Issue Date 12/06/2024",
        "Shift A inspected the main distribution board.",
        "The standby pump was tested and returned to service.",
        "All protective relays were checked and found normal.",
        "Supervisor approval is recorded below.",
    ]
    y = 190
    for line in lines:
        pd.text((90, y), line, fill=(15, 15, 15), font=_sans(34))
        y += 78
    flat = np.asarray(page)
    canvas_w, canvas_h = 1600, 1100
    canvas = np.full((canvas_h, canvas_w, 3), 70, dtype=np.uint8)
    src = np.array(
        [[0, 0], [page.width - 1, 0], [page.width - 1, page.height - 1], [0, page.height - 1]],
        dtype=np.float32,
    )
    # Slight perspective: top edge narrower than bottom edge.
    dst = np.array(
        [[250, 110], [1360, 165], [1325, 1010], [190, 965]], dtype=np.float32
    )
    matrix = cv2.getPerspectiveTransform(src, dst)
    warped = cv2.warpPerspective(flat, matrix, (canvas_w, canvas_h), flags=cv2.INTER_CUBIC)
    mask = cv2.warpPerspective(
        np.full((page.height, page.width), 255, dtype=np.uint8),
        matrix,
        (canvas_w, canvas_h),
        flags=cv2.INTER_NEAREST,
    )
    canvas[mask > 0] = warped[mask > 0]
    # Mild sensor noise.
    rng = np.random.default_rng(77)
    noisy = np.clip(canvas.astype(np.float32) + rng.normal(0, 2.0, canvas.shape), 0, 255).astype(np.uint8)
    path = dest / "perspective_document.png"
    Image.fromarray(noisy).save(path)
    return path


MERGED_FORM_ROWS = [
    ["Maintenance Log", "", "Date", "2024-06-12"],
    ["Record No.", "R-2024-07", "Issue", "Pump seal leak"],
    ["Sl. No.", "Problem or Issue", "Action Taken", "Spares Used"],
    ["", "", "", ""],
    ["1", "Seal leaking", "Replaced seal", "2 nos"],
]


def merged_signature_form(dest: Path) -> Path:
    """Bordered form with a merged header cell, an empty row and a signature."""
    img = Image.new("RGB", (1400, 1100), "white")
    draw = ImageDraw.Draw(img)
    x0, y0 = 100, 80
    col_widths = [260, 300, 300, 340]
    row_heights = [90, 90, 90, 90, 90]
    xs = [x0]
    for w in col_widths:
        xs.append(xs[-1] + w)
    ys = [y0]
    for h in row_heights:
        ys.append(ys[-1] + h)
    # Horizontal separators.
    for y in ys:
        draw.line([(xs[0], y), (xs[-1], y)], fill="black", width=4)
    # Vertical separators: column boundary 1 is missing in the header row only
    # (row 0, column 0 spans horizontally across columns 0 and 1).
    for c_idx, x in enumerate(xs):
        top = ys[1] if c_idx == 1 else ys[0]
        bottom = ys[-1]
        draw.line([(x, top), (x, bottom)], fill="black", width=4)
    for r_idx, row in enumerate(MERGED_FORM_ROWS):
        for c_idx, value in enumerate(row):
            if not value:
                continue
            font = _bold(34) if r_idx == 0 else _sans(34)
            draw.text((xs[c_idx] + 18, ys[r_idx] + 26), value, fill="black", font=font)
    # Signature-like pen strokes in the lower half of the page.
    points = []
    for i in range(180):
        t = i / 179.0
        sx = 840 + t * 380
        sy = 790 - 38 * np.sin(t * np.pi * 3.2) - 16 * np.sin(t * np.pi * 11.0)
        points.append((float(sx), float(sy)))
    draw.line(points, fill=(20, 20, 80), width=5, joint="curve")
    path = dest / "merged_signature_form.png"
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
        "perspective_document": perspective_document(dest),
        "merged_signature_form": merged_signature_form(dest),
    }


if __name__ == "__main__":
    for key, path in build_samples().items():
        print(f"{key}: {path}")
