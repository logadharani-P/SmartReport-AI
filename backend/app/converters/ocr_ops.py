"""OCR-driven conversion handlers: image -> DOCX, TXT, PPTX and real XLSX cells.

All OCR routes use adaptive preprocessing (per-image strategy selection, with
the original image preserved for review), preserve per-region/per-cell
confidence, keep original OCR text separate from grammar-corrected text and
attach a JSON metadata document used by the inline review interface.
"""
from __future__ import annotations

import statistics
from pathlib import Path
from typing import Any

import numpy as np
from docx import Document
from docx.enum.section import WD_ORIENT
from docx.enum.table import WD_ALIGN_VERTICAL, WD_ROW_HEIGHT_RULE
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Pt, RGBColor
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Side
from openpyxl.utils import get_column_letter
from pptx import Presentation
from pptx.util import Inches as PptxInches
from pptx.util import Pt as PptxPt

from app.converters.cell_values import parse_cell_scalar
from app.converters.common import ConversionContext, ConversionError
from app.core.config import settings
from app.ocr.engine import OCRLine, confidence_warning, ocr_manager
from app.ocr.layout import (
    TextBlock,
    blocks_to_text,
    build_layout_elements,
    detect_unlabeled_regions,
    lines_to_blocks,
)
from app.ocr.metadata import build_ocr_metadata
from app.ocr.preprocess import PreparedImage, load_image_rgb, prepare_image_for_ocr
from app.ocr.tables import ExtractedTable, detect_table_grids, extract_grid_table, table_from_ocr_lines
from app.services.grammar import grammar_service, is_correctable_text, write_text_file

MAX_TABLES_PER_IMAGE = 4
_EMU_PER_PX = 9525  # 96 DPI reference used to translate source pixels to DOCX units
_EXCEL_BORDER = Border(
    left=Side(style="thin", color="000000"),
    right=Side(style="thin", color="000000"),
    top=Side(style="thin", color="000000"),
    bottom=Side(style="thin", color="000000"),
)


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
    """Correct natural-language blocks only. Numeric/data-only and
    low-confidence blocks never leave the server; low-confidence text is
    flagged for human review instead of being silently rewritten."""
    info: dict[str, Any] = {
        "blocks_sent": 0,
        "blocks_corrected": 0,
        "blocks_preserved": 0,
        "blocks_low_confidence_skipped": 0,
    }
    for block in blocks:
        if not block.ocr_text:
            block.ocr_text = block.text
    if not ctx.grammar or not blocks:
        return info
    threshold = float(settings.ocr_min_confidence)
    refs: list[TextBlock] = []
    texts: list[str] = []
    for block in blocks:
        if block.confidence < threshold:
            info["blocks_low_confidence_skipped"] += 1
            continue
        if is_correctable_text(block.text):
            refs.append(block)
            texts.append(block.text)
        else:
            info["blocks_preserved"] += 1
    if info["blocks_low_confidence_skipped"]:
        ctx.warn(
            f"{info['blocks_low_confidence_skipped']} low-confidence text "
            f"{'block was' if info['blocks_low_confidence_skipped'] == 1 else 'blocks were'} left as recognised OCR "
            f"(below {threshold * 100:.0f}% confidence) for manual review instead of automatic grammar correction."
        )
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
    """Correct only natural-language, sufficiently confident table cells;
    numeric/date/identifier/formula cells are never sent to the grammar model."""
    info: dict[str, Any] = {
        "cells_sent": 0,
        "cells_corrected": 0,
        "cells_preserved": 0,
        "cells_low_confidence_skipped": 0,
    }
    for table in tables:
        table.ensure_metadata()
    if not ctx.grammar or not tables:
        return info
    threshold = float(settings.ocr_min_confidence)
    refs: list[tuple[ExtractedTable, int, int]] = []
    texts: list[str] = []
    non_empty = 0
    for table in tables:
        for r_idx, row in enumerate(table.rows):
            for c_idx, value in enumerate(row):
                if not value or not value.strip():
                    continue
                non_empty += 1
                conf = table.cell_confidences[r_idx][c_idx]
                if conf is not None and conf < threshold:
                    info["cells_low_confidence_skipped"] += 1
                    continue
                if is_correctable_text(value):
                    refs.append((table, r_idx, c_idx))
                    texts.append(value)
    info["cells_preserved"] = non_empty - len(texts) - info["cells_low_confidence_skipped"]
    if info["cells_low_confidence_skipped"]:
        ctx.warn(
            f"{info['cells_low_confidence_skipped']} low-confidence table "
            f"{'cell was' if info['cells_low_confidence_skipped'] == 1 else 'cells were'} left as recognised OCR "
            f"(below {threshold * 100:.0f}% confidence) for manual review instead of automatic grammar correction."
        )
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
    layout_elements: list[dict[str, Any]] | None = None,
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
        layout_elements=layout_elements,
    )


def _transform_table_to_original(table: ExtractedTable, prepared: PreparedImage) -> ExtractedTable:
    """Map table/cell/line boxes from prepared-image space back to the original image."""
    table.ensure_metadata()
    table.bbox = prepared.map_box_to_original(table.bbox)
    for r_idx, row in enumerate(table.cell_boxes):
        for c_idx, box in enumerate(row):
            if box is not None:
                table.cell_boxes[r_idx][c_idx] = prepared.map_box_to_original(box)
    for line in table.lines:
        line.box = prepared.map_box_to_original(line.box)
    return table


def _collect_layout(
    prepared: PreparedImage,
    regions: list[OCRLine],
    tables: list[ExtractedTable],
    blocks: list[TextBlock],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """Detect signature/non-text regions and assemble unified layout metadata."""
    unlabeled = detect_unlabeled_regions(prepared.original_rgb, regions, tables)
    layout_elements = build_layout_elements(blocks, tables, unlabeled)
    layout = _docx_layout(blocks, tables, layout_elements)
    return layout, layout_elements, unlabeled


def _extract_grid_tables(
    ctx: ConversionContext,
    prepared: PreparedImage,
    *,
    progress_start: int = 18,
    progress_span: int = 10,
) -> list[ExtractedTable]:
    """Detect grids on the geometry-normalised page and OCR each table cell."""
    grids = detect_table_grids(prepared.image_rgb)
    tables: list[ExtractedTable] = []
    total_grids = min(len(grids), MAX_TABLES_PER_IMAGE)
    for idx, grid in enumerate(grids[:total_grids]):
        ctx.progress(
            progress_start + int(progress_span * (idx + 1) / max(1, total_grids)),
            f"Reading table {idx + 1} cells with OCR",
        )
        try:
            extracted = extract_grid_table(prepared.image_rgb, grid)
        except ValueError:
            continue
        if extracted.non_empty_cells > 0:
            tables.append(_transform_table_to_original(extracted, prepared))
    return tables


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


def _set_docx_cell_borders(cell) -> None:
    tc_pr = cell._tc.get_or_add_tcPr()
    borders = tc_pr.find(qn("w:tcBorders"))
    if borders is None:
        borders = OxmlElement("w:tcBorders")
        tc_pr.append(borders)
    for edge in ("top", "left", "bottom", "right"):
        el = borders.find(qn(f"w:{edge}"))
        if el is None:
            el = OxmlElement(f"w:{edge}")
            borders.append(el)
        el.set(qn("w:val"), "single")
        el.set(qn("w:sz"), "4")
        el.set(qn("w:space"), "0")
        el.set(qn("w:color"), "000000")


def _set_docx_table_fixed(table) -> None:
    tbl_pr = table._tbl.tblPr
    layout = tbl_pr.find(qn("w:tblLayout"))
    if layout is None:
        layout = OxmlElement("w:tblLayout")
        tbl_pr.append(layout)
    layout.set(qn("w:type"), "fixed")


def _docx_alignment(value: str):
    return {
        "center": WD_ALIGN_PARAGRAPH.CENTER,
        "right": WD_ALIGN_PARAGRAPH.RIGHT,
    }.get(value, WD_ALIGN_PARAGRAPH.LEFT)


def _set_docx_cell_text(cell, value: str, alignment: str) -> None:
    paragraphs = list(cell.paragraphs)
    for extra in paragraphs[1:]:
        extra._element.getparent().remove(extra._element)
    paragraph = cell.paragraphs[0]
    for run in list(paragraph.runs):
        run._element.getparent().remove(run._element)
    paragraph.alignment = _docx_alignment(alignment)
    run = paragraph.add_run(value)
    run.font.size = Pt(10)


def _table_column_px(table: ExtractedTable, cols: int) -> list[float]:
    """Estimate column widths from detected cell geometry (fallback: equal)."""
    table.ensure_metadata()
    samples: list[list[float]] = [[] for _ in range(cols)]
    for r_idx, row in enumerate(table.rows):
        for c_idx in range(min(len(row), cols)):
            span = table.cell_spans[r_idx][c_idx] or (1, 1)
            if span[0] == 0 or span[1] != 1:
                continue
            box = table.cell_boxes[r_idx][c_idx]
            if box and box[2] > box[0]:
                samples[c_idx].append(float(box[2] - box[0]))
    known = [statistics.median(values) if values else 0.0 for values in samples]
    positive = [value for value in known if value > 0]
    fallback = statistics.median(positive) if positive else 120.0
    return [value if value > 0 else fallback for value in known]


def _table_row_px(table: ExtractedTable, rows: int) -> list[float | None]:
    table.ensure_metadata()
    heights: list[float | None] = []
    for r_idx in range(rows):
        samples: list[float] = []
        for c_idx, row in enumerate(table.cell_boxes[r_idx] if r_idx < len(table.cell_boxes) else []):
            span = table.cell_spans[r_idx][c_idx] or (1, 1)
            box = table.cell_boxes[r_idx][c_idx]
            if span[0] == 0 or span[1] == 0:
                continue
            if box and span[0] == 1 and box[3] > box[1]:
                samples.append(float(box[3] - box[1]))
        heights.append(statistics.median(samples) if samples else None)
    return heights


def _add_docx_table(doc, table: ExtractedTable, content_width_emu: int | None = None) -> None:
    if not table.rows:
        return
    table.ensure_metadata()
    cols = max((len(row) for row in table.rows), default=0)
    if cols == 0:
        return
    n_rows = len(table.rows)
    docx_table = doc.add_table(rows=n_rows, cols=cols)
    try:
        docx_table.style = "Table Grid"
    except KeyError:
        pass
    try:
        docx_table.autofit = False
        _set_docx_table_fixed(docx_table)
    except Exception:
        pass

    section = doc.sections[0]
    available = int(content_width_emu or (section.page_width - section.left_margin - section.right_margin))
    col_px = _table_column_px(table, cols)
    total_px = sum(col_px) or (120.0 * cols)
    # Prefer real source dimensions at 96 DPI, but fit within the page width.
    target_emu = min(available, int(total_px * _EMU_PER_PX))
    target_emu = max(target_emu, int(available * 0.35))
    scale = target_emu / max(1.0, total_px * _EMU_PER_PX)
    col_emu = [max(250000, int(px * _EMU_PER_PX * scale)) for px in col_px]
    # Normalise rounding so widths exactly sum to the target table width.
    if sum(col_emu) > target_emu and col_emu:
        factor = target_emu / float(sum(col_emu))
        col_emu = [max(200000, int(w * factor)) for w in col_emu]
    for c_idx in range(cols):
        docx_table.columns[c_idx].width = col_emu[c_idx]
        for r_idx in range(n_rows):
            docx_table.cell(r_idx, c_idx).width = col_emu[c_idx]

    row_heights = _table_row_px(table, n_rows)
    for r_idx, height_px in enumerate(row_heights):
        if height_px and height_px > 0:
            try:
                h_emu = int(height_px * _EMU_PER_PX * scale)
                h_emu = max(200000, min(1600000, h_emu))
                row = docx_table.rows[r_idx]
                row.height = h_emu
                row.height_rule = WD_ROW_HEIGHT_RULE.AT_LEAST
            except Exception:
                pass

    # Merge ranges first so cell text is written once into the merged origin.
    for r_idx in range(n_rows):
        for c_idx in range(cols):
            span = table.cell_spans[r_idx][c_idx] or (1, 1)
            row_span, col_span = int(span[0]), int(span[1])
            if row_span <= 1 and col_span <= 1:
                continue
            if row_span == 0 or col_span == 0:
                continue
            end_r = min(n_rows - 1, r_idx + row_span - 1)
            end_c = min(cols - 1, c_idx + col_span - 1)
            if end_r <= r_idx and end_c <= c_idx:
                continue
            try:
                origin = docx_table.cell(r_idx, c_idx)
                target = docx_table.cell(end_r, end_c)
                if origin._tc is not target._tc:
                    origin.merge(target)
            except Exception:
                # Merging is best-effort; cell values are still preserved.
                pass

    for r_idx in range(n_rows):
        for c_idx in range(cols):
            span = table.cell_spans[r_idx][c_idx] or (1, 1)
            covered = span[0] == 0 or span[1] == 0
            cell = docx_table.cell(r_idx, c_idx)
            if not covered:
                row = table.rows[r_idx]
                value = row[c_idx] if c_idx < len(row) else ""
                alignment = table.cell_alignments[r_idx][c_idx] if table.cell_alignments else "left"
                _set_docx_cell_text(cell, value, alignment)
            else:
                # Ensure covered slots keep at least one empty paragraph.
                if not cell.paragraphs:
                    cell.add_paragraph()
            try:
                cell.vertical_alignment = WD_ALIGN_VERTICAL.TOP
            except Exception:
                pass
            _set_docx_cell_borders(cell)
    doc.add_paragraph()


def _add_placeholder_paragraph(doc, text: str) -> None:
    paragraph = doc.add_paragraph()
    run = paragraph.add_run(text)
    run.italic = True
    run.font.size = Pt(9)
    run.font.color.rgb = RGBColor(0x66, 0x66, 0x66)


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


def _configure_docx_page(doc, image_size: tuple[int, int] | None) -> int:
    section = doc.sections[0]
    if image_size and image_size[0] > image_size[1] * 1.05:
        section.orientation = WD_ORIENT.LANDSCAPE
        section.page_width = Inches(11.69)
        section.page_height = Inches(8.27)
    else:
        section.orientation = WD_ORIENT.PORTRAIT
        section.page_width = Inches(8.27)
        section.page_height = Inches(11.69)
    section.left_margin = Inches(0.6)
    section.right_margin = Inches(0.6)
    section.top_margin = Inches(0.6)
    section.bottom_margin = Inches(0.6)
    return int(section.page_width - section.left_margin - section.right_margin)


def _render_docx(
    blocks: list[TextBlock],
    tables: list[ExtractedTable],
    layout: list[dict[str, Any]],
    out_path: Path,
    *,
    layout_elements: list[dict[str, Any]] | None = None,
    image_size: tuple[int, int] | None = None,
) -> None:
    doc = Document()
    normal = doc.styles["Normal"]
    normal.font.name = "Calibri"
    normal.font.size = Pt(11)
    content_width = _configure_docx_page(doc, image_size)
    elements = layout_elements or []
    rendered_any = False
    for entry in layout:
        kind = str(entry.get("kind", ""))
        try:
            idx = int(entry.get("index", -1))
        except (TypeError, ValueError):
            continue
        if kind == "block" and 0 <= idx < len(blocks):
            _add_block_to_docx(doc, blocks[idx])
            rendered_any = True
        elif kind == "table" and 0 <= idx < len(tables):
            _add_docx_table(doc, tables[idx], content_width)
            rendered_any = True
        elif kind in ("signature", "handwriting_region") and 0 <= idx < len(elements):
            if kind == "signature":
                _add_placeholder_paragraph(
                    doc,
                    "[Signature area detected in the original image — compare with the preserved source]",
                )
            else:
                _add_placeholder_paragraph(
                    doc,
                    "[Handwritten or unlabelled mark area detected in the original image — compare with the preserved source]",
                )
            rendered_any = True
    if not rendered_any:
        for block in blocks:
            _add_block_to_docx(doc, block)
        for table in tables:
            _add_docx_table(doc, table, content_width)
    doc.save(str(out_path))


def _docx_layout(
    blocks: list[TextBlock],
    tables: list[ExtractedTable],
    layout_elements: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    items: list[tuple[float, int, str, int]] = []
    for idx, block in enumerate(blocks):
        items.append((float(block.y), 0, "block", idx))
    for idx, table in enumerate(tables):
        items.append((float(table.bbox[1]), 1, "table", idx))
    if layout_elements:
        for idx, element in enumerate(layout_elements):
            kind = str(element.get("kind", ""))
            if kind in ("signature", "handwriting_region"):
                bbox = element.get("bbox") or [0.0, 0.0, 0.0, 0.0]
                items.append((float(bbox[1]), 2, kind, idx))
    items.sort(key=lambda entry: (entry[0], entry[1]))
    return [{"kind": kind, "index": idx} for _y, _prio, kind, idx in items]


def _write_xlsx_workbook(tables: list[ExtractedTable], out_path: Path) -> None:
    wb = Workbook()
    wb.remove(wb.active)
    for idx, table in enumerate(tables, start=1):
        table.ensure_metadata()
        ws = wb.create_sheet(title=f"Table {idx}"[:31])
        n_rows = len(table.rows)
        n_cols = max((len(row) for row in table.rows), default=0)
        if n_rows == 0 or n_cols == 0:
            continue
        col_px = _table_column_px(table, n_cols)
        for c_idx, width_px in enumerate(col_px, start=1):
            # Rough Excel character-width conversion (7 px per char at 96 DPI).
            char_width = max(8.0, min(60.0, width_px / 7.0))
            ws.column_dimensions[get_column_letter(c_idx)].width = round(char_width, 1)
        row_heights = _table_row_px(table, n_rows)
        for r_idx in range(n_rows):
            height_px = row_heights[r_idx] if r_idx < len(row_heights) else None
            if height_px and height_px > 0:
                # 96 px/in -> 72 pt/in.
                ws.row_dimensions[r_idx + 1].height = round(min(120.0, max(15.0, height_px * 0.75)), 1)
            row = table.rows[r_idx]
            for c_idx in range(n_cols):
                cell = ws.cell(row=r_idx + 1, column=c_idx + 1)
                span = table.cell_spans[r_idx][c_idx] or (1, 1)
                covered = span[0] == 0 or span[1] == 0
                raw = row[c_idx] if c_idx < len(row) else ""
                if not covered and raw is not None and str(raw).strip() != "":
                    value = parse_cell_scalar(str(raw))
                    cell.value = value
                    if isinstance(value, str):
                        # Guard against formula interpretation of text values.
                        cell.data_type = "s"
                alignment = table.cell_alignments[r_idx][c_idx] if table.cell_alignments else "left"
                horizontal = alignment if alignment in ("left", "center", "right") else "left"
                cell.alignment = Alignment(horizontal=horizontal, vertical="center", wrap_text=True)
                cell.border = _EXCEL_BORDER
        # Apply merged regions after styling so blank/covered cells exist too.
        for merged in table.merged_cells:
            r0, c0 = int(merged["row"]), int(merged["column"])
            r1 = min(n_rows - 1, r0 + int(merged["row_span"]) - 1)
            c1 = min(n_cols - 1, c0 + int(merged["col_span"]) - 1)
            if r1 <= r0 and c1 <= c0:
                continue
            ws.merge_cells(start_row=r0 + 1, start_column=c0 + 1, end_row=r1 + 1, end_column=c1 + 1)
            for rr in range(r0 + 1, r1 + 2):
                for cc in range(c0 + 1, c1 + 2):
                    target = ws.cell(row=rr, column=cc)
                    target.border = _EXCEL_BORDER
    if not wb.sheetnames:
        raise ConversionError("No readable table cells were detected in this image.")
    wb.save(str(out_path))


def _add_body_textbox(slide, blocks: list[TextBlock]) -> None:
    textbox = slide.shapes.add_textbox(PptxInches(0.8), PptxInches(1.75), PptxInches(11.7), PptxInches(5.0))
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
    prs.slide_width = PptxInches(13.333)
    prs.slide_height = PptxInches(7.5)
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
    layout = [{"kind": "block", "index": i} for i in range(len(blocks))]
    layout_elements = build_layout_elements(blocks, [], detect_unlabeled_regions(prepared.original_rgb, lines, []))
    _finalize_metadata(
        ctx,
        output_format="txt",
        prepared=prepared,
        regions=lines,
        tables=[],
        blocks=blocks,
        layout=layout,
        corrections=corrections,
        layout_elements=layout_elements,
    )
    return out_path


# --------------------------------------------------------------------------- image -> DOCX


def image_to_docx(ctx: ConversionContext) -> Path:
    image = load_image_rgb(ctx.source_path)
    ctx.progress(15, "Selecting OCR preprocessing")
    prepared = prepare_image_for_ocr(image)
    ctx.progress(28, "Analysing image for tables")
    tables = _extract_grid_tables(ctx, prepared, progress_start=30, progress_span=8)

    ctx.progress(40, "Recognising page text with OCR")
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
    layout, layout_elements, _unlabeled = _collect_layout(prepared, outside, tables, blocks)

    ctx.progress(80, "Reconstructing Word document")
    out_path = ctx.workdir / "ocr_document.docx"
    _render_docx(
        blocks,
        tables,
        layout,
        out_path,
        layout_elements=layout_elements,
        image_size=prepared.original_size,
    )
    _finalize_metadata(
        ctx,
        output_format="docx",
        prepared=prepared,
        regions=outside,
        tables=tables,
        blocks=blocks,
        layout=layout,
        corrections={**block_corr, **table_corr},
        layout_elements=layout_elements,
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
    layout = [{"kind": "block", "index": i} for i in range(len(blocks))]
    layout_elements = build_layout_elements(blocks, [], detect_unlabeled_regions(prepared.original_rgb, lines, []))
    _finalize_metadata(
        ctx,
        output_format="pptx",
        prepared=prepared,
        regions=lines,
        tables=[],
        blocks=blocks,
        layout=layout,
        corrections=corrections,
        layout_elements=layout_elements,
    )
    return out_path


# --------------------------------------------------------------------------- image -> XLSX


def image_to_xlsx(ctx: ConversionContext) -> Path:
    image = load_image_rgb(ctx.source_path)
    ctx.ocr_used = True
    ctx.progress(15, "Selecting OCR preprocessing")
    prepared = prepare_image_for_ocr(image)
    ctx.progress(25, "Detecting table grid lines")
    tables = _extract_grid_tables(ctx, prepared, progress_start=28, progress_span=16)

    regions: list[OCRLine] = []
    if not tables:
        # No bordered table found: OCR the page with adaptive preprocessing
        # and infer columns/rows from text alignment.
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

    layout, layout_elements, _unlabeled = _collect_layout(prepared, regions, tables, [])
    ctx.progress(78, "Writing real spreadsheet cells")
    out_path = ctx.workdir / "ocr_table.xlsx"
    _write_xlsx_workbook(tables, out_path)
    _finalize_metadata(
        ctx,
        output_format="xlsx",
        prepared=prepared,
        regions=regions,
        tables=tables,
        blocks=[],
        layout=layout,
        corrections=table_corr,
        layout_elements=layout_elements,
    )
    return out_path
