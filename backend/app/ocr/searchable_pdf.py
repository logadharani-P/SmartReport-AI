"""Build a searchable PDF (original image + invisible OCR text layer).

This is deliberately distinct from:
* the original-image PDF produced by ``image_to_pdf`` (raster only, no text), and
* digital/reconstructed PDFs produced by LibreOffice from editable DOCX/XLSX.

The searchable PDF keeps the original pixels unchanged and adds an invisible
text layer positioned from OCR region/cell boxes. It is searchable/selectable
but the page layout is NOT editable; edit the DOCX/XLSX/TXT output instead.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from app.converters.common import ConversionError

# Source image coordinates are treated as 96-DPI pixels.
_PT_PER_PX = 72.0 / 96.0


def _collect_text_entries(metadata: dict[str, Any]) -> list[tuple[tuple[float, float, float, float], str]]:
    entries: list[tuple[tuple[float, float, float, float], str]] = []
    for region in metadata.get("regions", []) or []:
        if not isinstance(region, dict):
            continue
        text = str(region.get("text") or "").strip()
        box = region.get("box")
        if not text or not isinstance(box, (list, tuple)) or len(box) != 4:
            continue
        try:
            bounds = tuple(float(v) for v in box)
        except (TypeError, ValueError):
            continue
        entries.append((bounds, text))  # type: ignore[arg-type]

    for table in metadata.get("tables", []) or []:
        if not isinstance(table, dict):
            continue
        rows = table.get("rows", []) or []
        n_rows = max(1, len(rows))
        n_cols = max(1, int(table.get("column_count") or max((len(r or []) for r in rows), default=0) or 1))
        table_box = table.get("bbox")
        try:
            tb = tuple(float(v) for v in table_box) if table_box and len(table_box) == 4 else None
        except (TypeError, ValueError):
            tb = None
        for r_idx, row in enumerate(rows):
            for c_idx, cell in enumerate(row or []):
                if not isinstance(cell, dict) or cell.get("covered_by_merge"):
                    continue
                text = str(cell.get("text") or "").strip()
                if not text:
                    continue
                box = cell.get("bbox")
                bounds: tuple[float, float, float, float] | None = None
                if isinstance(box, (list, tuple)) and len(box) == 4:
                    try:
                        bounds = tuple(float(v) for v in box)  # type: ignore[assignment]
                    except (TypeError, ValueError):
                        bounds = None
                if bounds is None and tb is not None:
                    # Estimated search-layer bounds for tables inferred from
                    # text alignment (where per-cell pixel boxes were not
                    # measured): split the table bbox evenly by row/column.
                    col = int(cell.get("column_index", c_idx))
                    row_i = int(cell.get("row_index", r_idx))
                    col_span = max(1, int(cell.get("col_span") or 1))
                    row_span = max(1, int(cell.get("row_span") or 1))
                    x0 = tb[0] + (tb[2] - tb[0]) * (col / n_cols)
                    x1 = tb[0] + (tb[2] - tb[0]) * (min(n_cols, col + col_span) / n_cols)
                    y0 = tb[1] + (tb[3] - tb[1]) * (row_i / n_rows)
                    y1 = tb[1] + (tb[3] - tb[1]) * (min(n_rows, row_i + row_span) / n_rows)
                    bounds = (x0, y0, x1, y1)
                if bounds is None:
                    continue
                entries.append((bounds, text))
    return entries


def build_searchable_pdf(
    metadata: dict[str, Any],
    source_image_path: Path,
    dest_path: Path,
) -> Path:
    """Create a PDF with the original image and an invisible OCR text layer."""
    import fitz

    if not source_image_path.is_file():
        raise ConversionError("The preserved original image is not available for this conversion.")
    entries = _collect_text_entries(metadata)
    if not entries:
        raise ConversionError("This conversion has no OCR text metadata to build a searchable PDF.")

    try:
        with Image_info(source_image_path) as (width_px, height_px):
            if width_px <= 0 or height_px <= 0:
                raise ConversionError("The preserved source image has invalid dimensions.")
            page_w = max(1.0, width_px * _PT_PER_PX)
            page_h = max(1.0, height_px * _PT_PER_PX)
            doc = fitz.open()
            try:
                page = doc.new_page(width=page_w, height=page_h)
                page.insert_image(fitz.Rect(0, 0, page_w, page_h), filename=str(source_image_path))
                for bounds, text in entries:
                    x0, y0, x1, y1 = bounds
                    rect = fitz.Rect(
                        max(0.0, x0 * _PT_PER_PX),
                        max(0.0, y0 * _PT_PER_PX),
                        min(page_w, x1 * _PT_PER_PX),
                        min(page_h, y1 * _PT_PER_PX),
                    )
                    if rect.width <= 1 or rect.height <= 1:
                        continue
                    cleaned = " ".join(text.split())
                    if not cleaned:
                        continue
                    font_size = max(4.0, min(18.0, rect.height * 0.72))
                    placed = False
                    for _attempt in range(4):
                        remaining = page.insert_textbox(
                            rect,
                            cleaned,
                            fontsize=font_size,
                            fontname="helv",
                            render_mode=3,
                            align=0,
                        )
                        if remaining >= 0:
                            placed = True
                            break
                        font_size *= 0.75
                    if not placed:
                        page.insert_text(
                            fitz.Point(rect.x0, rect.y1 - 1.0),
                            cleaned,
                            fontsize=max(3.0, min(font_size, 6.0)),
                            fontname="helv",
                            render_mode=3,
                        )
                dest_path.parent.mkdir(parents=True, exist_ok=True)
                doc.save(str(dest_path), garbage=3, deflate=True)
            finally:
                doc.close()
    except ConversionError:
        raise
    except Exception as exc:  # pragma: no cover - library/PyMuPDF specific
        raise ConversionError("The searchable PDF could not be generated from the source image and OCR text.") from exc
    if not dest_path.is_file() or dest_path.stat().st_size <= 0:
        raise ConversionError("The searchable PDF could not be generated.")
    return dest_path


class Image_info:
    """Context manager returning the decoded (width, height) of an image."""

    def __init__(self, path: Path) -> None:
        self._path = path
        self._image: Any = None

    def __enter__(self) -> tuple[int, int]:
        from PIL import Image, ImageOps

        with Image.open(self._path) as opened:
            self._image = ImageOps.exif_transpose(opened)
            return int(self._image.width), int(self._image.height)

    def __exit__(self, *_exc: Any) -> None:
        try:
            if self._image is not None:
                self._image.close()
        except Exception:
            pass
