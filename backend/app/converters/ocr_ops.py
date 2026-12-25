"""OCR-driven conversion handlers: image -> DOCX, TXT, PPTX and real XLSX cells.

All OCR routes use adaptive preprocessing (per-image strategy selection, with
the original image preserved for review), preserve per-region/per-cell
confidence, keep original OCR text separate from grammar-corrected text and
attach a JSON metadata document used by the inline review interface.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
from docx import Document
from docx.shared import Pt
from openpyxl import Workbook
from openpyxl.styles import Alignment
from openpyxl.utils import get_column_letter
from pptx import Presentation
from pptx.util import Inches, Pt as PptxPt

from app.converters.cell_values import parse_cell_scalar
from app.converters.common import ConversionContext, ConversionError
from app.core.config import settings
from app.ocr.engine import OCRLine, confidence_warning, ocr_manager
from app.ocr.layout import TextBlock, blocks_to_text, lines_to_blocks
from app.ocr.metadata import build_ocr_metadata
from app.ocr.preprocess import PreparedImage, load_image_rgb, prepare_image_for_ocr
from app.ocr.tables import ExtractedTable, detect_table_grids, extract_grid_table, table_from_ocr_lines
from app.services.grammar import grammar_service, is_correctable_text, write_text_file

MAX_TABLES_PER_IMAGE = 4


# --------------------------------------------------------------------------- helpers


def _lines_outside_tables(lines: list[OCRLine], tables: list[ExtractedTable]) -> list[OCRLine]:
    if not tables:
        return lines
    kept: list[OCRLine] = []
    for line in lines:
        inside = False
        for table in tables:
            x0, y0, x1, y1 = table.bbox
            if x0 - 2 <= line.cx <= x1 + 2 and y0 - 2 <= line.cy <= y1 + 2:
                inside = True
                break
        if not inside:
            kept.append(line)
    return kept


def _correct_blocks(ctx: ConversionContext, blocks: list[TextBlock]) -> dict[str, Any]:
    """Correct natural-language blocks only. Numeric/data-only blocks never leave the server."""
    info: dict[str, Any] = {"blocks_sent": 0, "blocks_corrected": 0, "blocks_preserved": 0}
    for block in blocks:
        if not block.ocr_text:
            block.ocr_text = block.text
    if not ctx.grammar or not blocks:
        return info
    refs: list[TextBlock] = []
    texts: list[str] = []
    for block in blocks:
        if is_correctable_text(block.text):
            refs.append(block)
            texts.append(block.text)
        else:
            info["blocks_preserved"] += 1
    if not texts:
        return info
    ctx.progress(58, "Correcting grammar with AI")
    corrected = grammar_service.correct_texts(texts, label="OCR text")
    info["blocks_sent"] = len(texts)
    for block, new_text in zip(refs, corrected):
        if new_text != block.text:
            info["blocks_corrected"] += 1
        block.text = new_text
    return info


def _correct_tables(ctx: ConversionContext, tables: list[ExtractedTable]) -> dict[str, Any]:
    """Correct only natural-language table cells; numeric/date/identifier/formula
    cells are never sent to the grammar model."""
    info: dict[str, Any] = {
        "cells_sent": 0,
        "cells_corrected": 0,
        "cells_preserved": 0,
    }
    for table in tables:
        table.ensure_metadata()
    if not ctx.grammar or not tables:
        return info
    refs: list[tuple[ExtractedTable, int, int]] = []
    texts: list[str] = []
    non_empty = 0
    for table in tables:
        for r_idx, row in enumerate(table.rows):
            for c_idx, value in enumerate(row):
                if not value or not value.strip():
                    continue
                non_empty += 1
                if is_correctable_text(value):
                    refs.append((table, r_idx, c_idx))
                    texts.append(value)
    info["cells_preserved"] = non_empty - len(texts)
    if not texts:
        return info
    ctx.progress(62, "Correcting text cells with AI")
    corrected = grammar_service.correct_texts(texts, label="table text")
    info["cells_sent"] = len(texts)
    for (table, r_idx, c_idx), new_value in zip(refs, corrected):
        table.cell_grammar_texts[r_idx][c_idx] = new_value
        if new_value != table.rows[r_idx][c_idx]:
            info["cells_corrected"] += 1
        table.rows[r_idx][c_idx] = new_value
    return info


def _full_page_ocr(
    ctx: ConversionContext,
    prepared: PreparedImage,
    *,
    percent: int = 46,
    message: str = "Recognising text with OCR",
) -> list[OCRLine]:
    ctx.progress(percent, message)
    lines = ocr_manager.recognize(prepared.image_rgb)
    ctx.ocr_used = True
    return lines


def _finalize_metadata(
    ctx: ConversionContext,
    *,
    output_format: str,
    prepared: PreparedImage,
    regions: list[OCRLine],
    tables: list[ExtractedTable],
    blocks: list[TextBlock],
    layout: list[dict[str, Any]],
    corrections: dict[str, Any],
) -> None:
    payload = dict(corrections)
    payload["grammar_requested"] = bool(ctx.grammar)
    ctx.ocr_metadata = build_ocr_metadata(
        output_format=output_format,
        prepared=prepared,
        regions=regions,
        tables=tables,
        blocks=blocks,
        layout=layout,
        engine_label=ctx.engine_label,
        corrections=payload,
        warnings=list(ctx.warnings),
        threshold=settings.ocr_min_confidence,
    )


def _grid_only_prepared(image: np.ndarray) -> PreparedImage:
    """Lightweight preprocessing record for grid-cell-only OCR (no full-page probe)."""
    h, w = image.shape[:2]
    diagnostics: dict[str, Any] = {
        "strategy": "grid_cell_enhancement",
        "orientation_angle": 0,
        "skew_angle": 0.0,
        "upscale_factor": 1.0,
        "input_size": [int(w), int(h)],
        "prepared_size": [int(w), int(h)],
        "candidates": [],
        "note": "Bordered grid cells were cropped from the original image and enhanced individually.",
    }
    return PreparedImage(
        image_rgb=image,
        original_rgb=image,
        strategy="grid_cell_enhancement",
        diagnostics=diagnostics,
    )


# --------------------------------------------------------------------------- renderers (shared with review regeneration)


def _add_docx_table(doc, table: ExtractedTable) -> None:
    if not table.rows:
        return
    table.ensure_metadata()
    cols = max((len(row) for row in table.rows), default=0)
    if cols == 0:
        return
    docx_table = doc.add_table(rows=len(table.rows), cols=cols)
    try:
        docx_table.style = "Table Grid"
    except KeyError:
        pass
    for r_idx, row in enumerate(table.rows):
        for c_idx in range(cols):
            value = row[c_idx] if c_idx < len(row) else ""
            cell = docx_table.cell(r_idx, c_idx)
            cell.text = ""
            paragraph = cell.paragraphs[0]
            run = paragraph.add_run(value)
            run.font.size = Pt(10)
    doc.add_paragraph()


def _add_block_to_docx(doc, block: TextBlock) -> None:
    if block.kind == "heading1":
        doc.add_heading(block.text, level=1)
    elif block.kind == "heading2":
        doc.add_heading(block.text, level=2)
    elif block.kind == "bullet":
        doc.add_paragraph(block.text, style="List Bullet")
    elif block.kind == "numbered":
        doc.add_paragraph(block.text, style="List Number")
    else:
        doc.add_paragraph(block.text)


def _render_docx(
    blocks: list[TextBlock],
    tables: list[ExtractedTable],
    layout: list[dict[str, Any]],
    out_path: Path,
) -> None:
    doc = Document()
    normal = doc.styles["Normal"]
    normal.font.name = "Calibri"
    normal.font.size = Pt(11)
    for entry in layout:
        kind = str(entry.get("kind", ""))
        try:
            idx = int(entry.get("index", -1))
        except (TypeError, ValueError):
            continue
        if kind == "block" and 0 <= idx < len(blocks):
            _add_block_to_docx(doc, blocks[idx])
        elif kind == "table" and 0 <= idx < len(tables):
            _add_docx_table(doc, tables[idx])
    doc.save(str(out_path))


def _docx_layout(blocks: list[TextBlock], tables: list[ExtractedTable]) -> list[dict[str, Any]]:
    items: list[tuple[float, int, str, int]] = []
    for idx, block in enumerate(blocks):
        items.append((float(block.y), 0, "block", idx))
    for idx, table in enumerate(tables):
        items.append((float(table.bbox[1]), 1, "table", idx))
    items.sort(key=lambda entry: (entry[0], entry[1]))
    return [{"kind": kind, "index": idx} for _y, _prio, kind, idx in items]


def _write_xlsx_workbook(tables: list[ExtractedTable], out_path: Path) -> None:
    wb = Workbook()
    wb.remove(wb.active)
    for idx, table in enumerate(tables, start=1):
        ws = wb.create_sheet(title=f"Table {idx}"[:31])
        widths: dict[int, int] = {}
        for r_idx, row in enumerate(table.rows, start=1):
            for c_idx, raw in enumerate(row, start=1):
                if raw is None or str(raw).strip() == "":
                    continue
                value = parse_cell_scalar(str(raw))
                cell = ws.cell(row=r_idx, column=c_idx, value=value)
                if isinstance(value, str):
                    cell.data_type = "s"
                    if len(value) > 40:
                        cell.alignment = Alignment(wrap_text=True, vertical="top")
                    widths[c_idx] = min(max(widths.get(c_idx, 10), len(value) + 2), 48)
                else:
                    widths[c_idx] = max(widths.get(c_idx, 10), len(str(value)) + 2)
        for c_idx, width in widths.items():
            ws.column_dimensions[get_column_letter(c_idx)].width = width
    if not wb.sheetnames:
        raise ConversionError("No readable table cells were detected in this image.")
    wb.save(str(out_path))


def _add_body_textbox(slide, blocks: list[TextBlock]) -> None:
    textbox = slide.shapes.add_textbox(Inches(0.8), Inches(1.75), Inches(11.7), Inches(5.0))
    frame = textbox.text_frame
    frame.word_wrap = True
    first = True
    for block in blocks:
        paragraph = frame.paragraphs[0] if first else frame.add_paragraph()
        first = False
        text = f"• {block.text}" if block.kind == "bullet" else block.text
        run = paragraph.add_run()
        run.text = text
        run.font.size = PptxPt(20) if block.kind.startswith("heading") else PptxPt(18)
        if block.kind.startswith("heading"):
            run.font.bold = True
        paragraph.space_after = PptxPt(8)
        if block.kind == "numbered":
            paragraph.level = 0
        elif block.kind == "bullet":
            paragraph.level = 0


def _render_pptx(
    blocks: list[TextBlock],
    out_path: Path,
    *,
    ctx: ConversionContext | None = None,
) -> None:
    prs = Presentation()
    prs.slide_width = Inches(13.333)
    prs.slide_height = Inches(7.5)
    try:
        title_only_layout = prs.slide_layouts[5]
    except IndexError:
        title_only_layout = prs.slide_layouts[6]

    use_first_as_title = bool(blocks) and (
        blocks[0].kind in ("heading1", "heading2") or len(blocks) == 1
    )
    if use_first_as_title:
        title_text = blocks[0].text.strip()[:140] or "Extracted Text"
        content = blocks[1:]
    else:
        title_text = "Extracted Text"
        content = blocks

    slide = prs.slides.add_slide(title_only_layout)
    if slide.shapes.title is not None:
        slide.shapes.title.text = title_text
        for paragraph in slide.shapes.title.text_frame.paragraphs:
            for run in paragraph.runs:
                run.font.size = PptxPt(32)

    chunks: list[list[TextBlock]] = []
    if not content:
        chunks = [[]]
    else:
        max_per_slide = 10
        for start in range(0, len(content), max_per_slide):
            chunks.append(content[start : start + max_per_slide])
    if chunks[0]:
        _add_body_textbox(slide, chunks[0])
    for idx, chunk in enumerate(chunks[1:], start=2):
        extra = prs.slides.add_slide(title_only_layout)
        if extra.shapes.title is not None:
            extra.shapes.title.text = f"{title_text} (continued {idx})"[:150]
        _add_body_textbox(extra, chunk)

    remaining = chunks[1:]
    if ctx is not None and len(remaining) >= 1:
        ctx.warn(
            "Slide layout was reconstructed as editable text; the original visual positioning is not preserved."
        )
    prs.save(str(out_path))


# --------------------------------------------------------------------------- image -> TXT


def image_to_txt(ctx: ConversionContext) -> Path:
    image = load_image_rgb(ctx.source_path)
    ctx.progress(28, "Selecting OCR preprocessing")
    prepared = prepare_image_for_ocr(image)
    raw_lines = _full_page_ocr(ctx, prepared, percent=50, message="Recognising text with OCR")
    lines = prepared.to_original_lines(raw_lines)
    if not raw_lines:
        raise ConversionError(
            "No readable text was detected in this image. Use a clearer, higher-resolution image "
            "with visible text and try again."
        )
    confidence_warning(raw_lines, ctx)
    blocks = lines_to_blocks(lines)
    if not blocks:
        raise ConversionError("No readable text blocks could be reconstructed from this image.")
    corrections = _correct_blocks(ctx, blocks)
    ctx.progress(82, "Building text output")
    text = blocks_to_text(blocks)
    if not text.strip():
        raise ConversionError("No readable text could be reconstructed from this image.")
    out_path = ctx.workdir / "image_text.txt"
    write_text_file(out_path, text + "\n")
    _finalize_metadata(
        ctx,
        output_format="txt",
        prepared=prepared,
        regions=lines,
        tables=[],
        blocks=blocks,
        layout=[{"kind": "block", "index": i} for i in range(len(blocks))],
        corrections=corrections,
    )
    return out_path


# --------------------------------------------------------------------------- image -> DOCX


def image_to_docx(ctx: ConversionContext) -> Path:
    image = load_image_rgb(ctx.source_path)
    ctx.progress(15, "Analysing image for tables")
    grids = detect_table_grids(image)
    tables: list[ExtractedTable] = []
    total_grids = min(len(grids), MAX_TABLES_PER_IMAGE)
    for idx, grid in enumerate(grids[:total_grids]):
        ctx.progress(18 + int(10 * (idx + 1) / max(1, total_grids)), f"Reading table {idx + 1} cells with OCR")
        try:
            extracted = extract_grid_table(image, grid)
        except ValueError:
            continue
        if extracted.non_empty_cells > 0:
            tables.append(extracted)

    ctx.progress(30, "Selecting OCR preprocessing")
    prepared = prepare_image_for_ocr(image)
    raw_full = _full_page_ocr(ctx, prepared, percent=40, message="Recognising page text with OCR")
    full_lines = prepared.to_original_lines(raw_full)
    outside = _lines_outside_tables(full_lines, tables)
    blocks = lines_to_blocks(outside)
    if not blocks and not tables:
        raise ConversionError(
            "No readable text or tables were detected in this image. Use a clearer, higher-resolution "
            "image and try again."
        )
    all_lines: list[OCRLine] = [line for table in tables for line in table.lines] + outside
    confidence_warning(all_lines, ctx)

    block_corr = _correct_blocks(ctx, blocks)
    table_corr = _correct_tables(ctx, tables)
    layout = _docx_layout(blocks, tables)

    ctx.progress(80, "Reconstructing Word document")
    out_path = ctx.workdir / "ocr_document.docx"
    _render_docx(blocks, tables, layout, out_path)
    _finalize_metadata(
        ctx,
        output_format="docx",
        prepared=prepared,
        regions=outside,
        tables=tables,
        blocks=blocks,
        layout=layout,
        corrections={**block_corr, **table_corr},
    )
    return out_path


# --------------------------------------------------------------------------- image -> PPTX


def image_to_pptx(ctx: ConversionContext) -> Path:
    image = load_image_rgb(ctx.source_path)
    ctx.progress(28, "Selecting OCR preprocessing")
    prepared = prepare_image_for_ocr(image)
    raw_lines = _full_page_ocr(ctx, prepared, percent=46, message="Recognising text with OCR")
    lines = prepared.to_original_lines(raw_lines)
    if not raw_lines:
        raise ConversionError(
            "No readable text was detected in this image, so no editable slides could be created."
        )
    confidence_warning(raw_lines, ctx)
    blocks = lines_to_blocks(lines)
    if not blocks:
        raise ConversionError("No readable text blocks could be reconstructed from this image.")
    corrections = _correct_blocks(ctx, blocks)

    ctx.progress(78, "Building editable slides")
    out_path = ctx.workdir / "ocr_slides.pptx"
    _render_pptx(blocks, out_path, ctx=ctx)
    _finalize_metadata(
        ctx,
        output_format="pptx",
        prepared=prepared,
        regions=lines,
        tables=[],
        blocks=blocks,
        layout=[{"kind": "block", "index": i} for i in range(len(blocks))],
        corrections=corrections,
    )
    return out_path


# --------------------------------------------------------------------------- image -> XLSX


def image_to_xlsx(ctx: ConversionContext) -> Path:
    image = load_image_rgb(ctx.source_path)
    ctx.progress(18, "Detecting table grid lines")
    grids = detect_table_grids(image)
    tables: list[ExtractedTable] = []
    ctx.ocr_used = True
    total_grids = min(len(grids), MAX_TABLES_PER_IMAGE)
    for idx, grid in enumerate(grids[:total_grids]):
        ctx.progress(
            25 + int(20 * (idx + 1) / max(1, total_grids)),
            f"Reading table {idx + 1} cells with OCR",
        )
        try:
            extracted = extract_grid_table(image, grid)
        except ValueError:
            continue
        if extracted.non_empty_cells > 0:
            tables.append(extracted)

    prepared: PreparedImage | None = None
    regions: list[OCRLine] = []
    if not tables:
        # No bordered table found: OCR the page with adaptive preprocessing
        # and infer columns/rows from text alignment.
        ctx.progress(28, "No grid found; selecting OCR preprocessing")
        prepared = prepare_image_for_ocr(image)
        ctx.progress(34, "No grid found; recognising text for table inference")
        raw_lines = _full_page_ocr(
            ctx, prepared, percent=40, message="Recognising text for table inference"
        )
        lines = prepared.to_original_lines(raw_lines)
        regions = lines
        inferred = table_from_ocr_lines(lines)
        if inferred is None or inferred.non_empty_cells == 0:
            raise ConversionError(
                "No table structure could be detected in this image. Image-to-XLSX needs visible table grid lines "
                "or clearly aligned rows and columns. Try a sharper, straight-on image of the table, or convert to "
                "TXT/DOCX instead."
            )
        tables.append(inferred)
        ctx.warn(
            "No grid lines were detected; the table structure was inferred from text alignment. "
            "Check the rows and columns before relying on the result."
        )

    all_lines: list[OCRLine] = [line for table in tables for line in table.lines]
    confidence_warning(all_lines, ctx)
    table_corr = _correct_tables(ctx, tables)
    if table_corr.get("cells_corrected", 0) or table_corr.get("cells_sent", 0):
        if ctx.grammar:
            ctx.warn(
                "AI grammar correction was applied only to natural-language text cells; numeric values, dates and "
                "identifiers were left untouched."
            )

    ctx.progress(78, "Writing real spreadsheet cells")
    out_path = ctx.workdir / "ocr_table.xlsx"
    _write_xlsx_workbook(tables, out_path)
    if prepared is None:
        prepared = _grid_only_prepared(image)
    _finalize_metadata(
        ctx,
        output_format="xlsx",
        prepared=prepared,
        regions=regions,
        tables=tables,
        blocks=[],
        layout=[{"kind": "table", "index": i} for i in range(len(tables))],
        corrections=table_corr,
    )
    return out_path
