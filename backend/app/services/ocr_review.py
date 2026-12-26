"""Regenerate OCR conversion outputs from reviewed metadata.

Used after manual review edits so downloaded files match the reviewed cells
while the original OCR text and grammar-corrected text remain stored separately
in the metadata.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from app.converters.common import ConversionError
from app.converters.ocr_ops import (
    _render_docx,
    _render_pptx,
    _write_xlsx_workbook,
)
from app.ocr.metadata import metadata_to_blocks, metadata_to_table
from app.services.grammar import write_text_file


def regenerate_ocr_output(metadata: dict[str, Any], output_format: str, dest_path: Path) -> Path:
    """Write ``dst_format`` output from the current metadata rows/blocks."""
    fmt = (output_format or metadata.get("output_format") or "").lower()
    blocks = metadata_to_blocks(metadata)
    tables = [metadata_to_table(record) for record in metadata.get("tables", [])]
    layout = metadata.get("layout") or []
    layout_elements = metadata.get("layout_elements") or []
    image_meta = metadata.get("image") or {}
    image_size = None
    if image_meta.get("original_width") and image_meta.get("original_height"):
        image_size = (int(image_meta["original_width"]), int(image_meta["original_height"]))
    if not layout:
        layout = [{"kind": "block", "index": i} for i in range(len(blocks))]
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    if fmt == "xlsx":
        _write_xlsx_workbook(tables, dest_path)
    elif fmt == "docx":
        _render_docx(
            blocks,
            tables,
            layout,
            dest_path,
            layout_elements=layout_elements,
            image_size=image_size,
        )
    elif fmt == "pptx":
        _render_pptx(blocks, dest_path)
    elif fmt == "txt":
        text = ""
        if blocks:
            from app.ocr.layout import blocks_to_text

            text = blocks_to_text(blocks)
        if not text.strip():
            raise ConversionError("No OCR text is available to rebuild the text output.")
        write_text_file(dest_path, text + "\n")
    else:
        raise ConversionError(
            f"Review edits cannot be regenerated for output format '{fmt}'."
        )
    if not dest_path.is_file() or dest_path.stat().st_size <= 0:
        raise ConversionError("Regenerating the reviewed output produced an empty file.")
    return dest_path
