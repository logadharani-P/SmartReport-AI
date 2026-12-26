"""Serialization, review-state updates and public views for OCR metadata."""
from __future__ import annotations

import copy
from typing import Any

from app.ocr.engine import OCRLine, confidence_stats
from app.ocr.layout import TextBlock
from app.ocr.tables import ExtractedTable

METADATA_VERSION = 1


def _low_confidence(confidence: float | None, threshold: float) -> bool:
    return confidence is not None and confidence < threshold


def table_to_metadata(table: ExtractedTable, index: int, threshold: float) -> dict[str, Any]:
    table.ensure_metadata()
    cell_rows: list[list[dict[str, Any]]] = []
    confidence_matrix: list[list[float | None]] = []
    low_cells = 0
    merged_cells: list[dict[str, Any]] = []
    for r, row in enumerate(table.rows):
        cells: list[dict[str, Any]] = []
        conf_row: list[float | None] = []
        for c, value in enumerate(row):
            span = table.cell_spans[r][c] or (1, 1)
            row_span, col_span = int(span[0]), int(span[1])
            covered = row_span == 0 or col_span == 0
            origin_span = (max(1, row_span), max(1, col_span))
            box = table.cell_boxes[r][c] if table.cell_boxes else None
            alignment = table.cell_alignments[r][c] if table.cell_alignments else "left"
            conf = None if covered else table.cell_confidences[r][c]
            # Empty cells carry no confidence and are never flagged.
            if not value.strip():
                conf = None
            low = _low_confidence(conf, threshold)
            if low:
                low_cells += 1
            conf_row.append(conf)
            if not covered and (origin_span[0] > 1 or origin_span[1] > 1):
                merged_cells.append(
                    {
                        "row": r,
                        "column": c,
                        "row_span": origin_span[0],
                        "col_span": origin_span[1],
                        "bbox": [round(float(v), 1) for v in box] if box else None,
                    }
                )
            cells.append(
                {
                    "row_index": r,
                    "column_index": c,
                    "bbox": [round(float(v), 1) for v in box] if box else None,
                    "row_span": row_span,
                    "col_span": col_span,
                    "merged": bool(not covered and (origin_span[0] > 1 or origin_span[1] > 1)),
                    "covered_by_merge": covered,
                    "alignment": alignment,
                    "text": value,
                    "ocr_text": table.cell_ocr_texts[r][c],
                    "grammar_text": table.cell_grammar_texts[r][c],
                    "engine_raw_text": table.cell_engine_texts[r][c],
                    "confidence": conf,
                    "low_confidence": low,
                    "reviewed": bool(table.cell_reviewed[r][c]),
                    "edited": bool(table.cell_edited[r][c]),
                }
            )
        cell_rows.append(cells)
        confidence_matrix.append(conf_row)
    column_count = max((len(row) for row in table.rows), default=0)
    return {
        "index": index,
        "id": f"table-{index + 1}",
        "source": table.source,
        "sheet_name": f"Table {index + 1}",
        "bbox": [round(float(v), 1) for v in table.bbox],
        "row_count": len(table.rows),
        "column_count": column_count,
        "rows": cell_rows,
        "confidence_matrix": confidence_matrix,
        "merged_cells": merged_cells,
        "low_confidence_cells": low_cells,
    }


def metadata_to_table(record: dict[str, Any]) -> ExtractedTable:
    """Rebuild an ExtractedTable from stored metadata (used to regenerate output)."""
    rows: list[list[str]] = []
    conf: list[list[float | None]] = []
    ocr: list[list[str]] = []
    engine: list[list[str]] = []
    grammar: list[list[str | None]] = []
    reviewed: list[list[bool]] = []
    edited: list[list[bool]] = []
    boxes: list[list[tuple[float, float, float, float] | None]] = []
    spans: list[list[tuple[int, int] | None]] = []
    alignments: list[list[str]] = []
    for raw_row in record.get("rows", []):
        row_values: list[str] = []
        row_conf: list[float | None] = []
        row_ocr: list[str] = []
        row_engine: list[str] = []
        row_grammar: list[str | None] = []
        row_reviewed: list[bool] = []
        row_edited: list[bool] = []
        row_boxes: list[tuple[float, float, float, float] | None] = []
        row_spans: list[tuple[int, int] | None] = []
        row_alignments: list[str] = []
        for cell in raw_row:
            if not isinstance(cell, dict):
                continue
            covered = bool(cell.get("covered_by_merge", False))
            raw_span = cell.get("row_span", 0 if covered else 1)
            raw_col_span = cell.get("col_span", 0 if covered else 1)
            row_span = max(0, int(raw_span if raw_span is not None else 1))
            col_span = max(0, int(raw_col_span if raw_col_span is not None else 1))
            if covered or row_span == 0 or col_span == 0:
                row_spans.append((0, 0))
            else:
                row_spans.append((max(1, row_span), max(1, col_span)))
            raw_box = cell.get("bbox")
            if isinstance(raw_box, (list, tuple)) and len(raw_box) == 4 and not covered:
                row_boxes.append(tuple(float(v) for v in raw_box))  # type: ignore[arg-type]
            else:
                row_boxes.append(None)
            row_alignments.append(str(cell.get("alignment") or "left"))
            row_values.append("" if covered else str(cell.get("text", "")))
            cval = cell.get("confidence")
            row_conf.append(None if covered or cval is None else float(cval))
            row_ocr.append("" if covered else str(cell.get("ocr_text", "")))
            engine_val = cell.get("engine_raw_text")
            row_engine.append(
                "" if covered else (str(engine_val) if engine_val is not None else str(cell.get("ocr_text", "")))
            )
            grammar_val = cell.get("grammar_text")
            row_grammar.append(str(grammar_val) if grammar_val is not None and not covered else None)
            row_reviewed.append(bool(cell.get("reviewed", False)) and not covered)
            row_edited.append(bool(cell.get("edited", False)) and not covered)
        rows.append(row_values)
        conf.append(row_conf)
        ocr.append(row_ocr)
        engine.append(row_engine)
        grammar.append(row_grammar)
        reviewed.append(row_reviewed)
        edited.append(row_edited)
        boxes.append(row_boxes)
        spans.append(row_spans)
        alignments.append(row_alignments)
    bbox = record.get("bbox") or [0.0, 0.0, 0.0, 0.0]
    return ExtractedTable(
        rows=rows,
        lines=[],
        source=str(record.get("source", "grid")),
        bbox=(float(bbox[0]), float(bbox[1]), float(bbox[2]), float(bbox[3])),
        cell_confidences=conf,
        cell_ocr_texts=ocr,
        cell_engine_texts=engine,
        cell_grammar_texts=grammar,
        cell_reviewed=reviewed,
        cell_edited=edited,
        cell_boxes=boxes,
        cell_spans=spans,
        cell_alignments=alignments,
    )


def metadata_to_blocks(metadata: dict[str, Any]) -> list[TextBlock]:
    blocks: list[TextBlock] = []
    for idx, record in enumerate(metadata.get("blocks", [])):
        box = record.get("bbox") if isinstance(record.get("bbox"), (list, tuple)) else None
        blocks.append(
            TextBlock(
                kind=str(record.get("kind", "paragraph")),
                text=str(record.get("text", "")),
                y=float(record.get("y", idx)),
                x=float(record.get("x", box[0] if box else 0.0)),
                height=float(record.get("height", (box[3] - box[1]) if box and len(box) == 4 else 1.0)),
                last_bottom=float(record.get("last_bottom", box[3] if box and len(box) == 4 else 0.0)),
                confidence=float(record.get("confidence") or 0.0),
                ocr_text=str(record.get("ocr_text", record.get("text", ""))),
            )
        )
    return blocks


def build_ocr_metadata(
    *,
    output_format: str,
    prepared: Any,
    regions: list[OCRLine],
    tables: list[ExtractedTable],
    blocks: list[TextBlock],
    layout: list[dict[str, Any]],
    engine_label: str | None,
    corrections: dict[str, Any],
    warnings: list[str],
    threshold: float,
    layout_elements: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Build the JSON-serializable OCR metadata attached to a conversion."""
    from app.core.config import settings

    thresholds = float(threshold if threshold is not None else settings.ocr_min_confidence)
    region_records: list[dict[str, Any]] = []
    for idx, line in enumerate(regions):
        conf = max(0.0, min(1.0, float(line.confidence)))
        raw_text = line.raw_text if line.raw_text is not None else line.text
        region_records.append(
            {
                "index": idx,
                "text": line.text,
                "raw_text": raw_text,
                "spacing_restored": bool(raw_text != line.text),
                "confidence": round(conf, 4),
                "low_confidence": _low_confidence(conf, thresholds),
                "box": [round(float(v), 1) for v in line.box],
            }
        )

    block_records: list[dict[str, Any]] = []
    for idx, block in enumerate(blocks):
        conf = max(0.0, min(1.0, float(block.confidence)))
        ocr_text = block.ocr_text or block.text
        box = getattr(block, "bbox", None)
        block_records.append(
            {
                "index": idx,
                "kind": block.kind,
                "text": block.text,
                "ocr_text": ocr_text,
                "corrected": bool(ocr_text != block.text),
                "confidence": round(conf, 4),
                "low_confidence": _low_confidence(conf, thresholds),
                "x": round(float(block.x), 1),
                "y": round(float(block.y), 1),
                "height": round(float(block.height), 1),
                "last_bottom": round(float(block.last_bottom), 1),
                "bbox": [round(float(v), 1) for v in box] if box else None,
            }
        )

    table_records = [table_to_metadata(table, idx, thresholds) for idx, table in enumerate(tables)]

    stats_lines: list[OCRLine] = list(regions)
    if not stats_lines:
        stats_lines = [line for table in tables for line in table.lines]
    avg_conf, low_ratio = confidence_stats(stats_lines) if stats_lines else (0.0, 1.0)

    original_w, original_h = prepared.original_size
    prepared_w, prepared_h = prepared.prepared_size
    low_cells_total = sum(int(t.get("low_confidence_cells", 0)) for t in table_records)
    total_cells = sum(
        1
        for t in table_records
        for row in t.get("rows", [])
        for cell in row
        if str(cell.get("text", "")).strip() or str(cell.get("ocr_text", "")).strip()
    )
    return {
        "version": METADATA_VERSION,
        "output_format": output_format,
        "engine": engine_label or "",
        "confidence_threshold": thresholds,
        "confidence_note": (
            "Confidence values are self-reported by the OCR engine per text box/cell; "
            "they are not measured recognition accuracy and are never increased by edits."
        ),
        "average_confidence": round(float(avg_conf), 4),
        "low_confidence_region_ratio": round(float(low_ratio), 4),
        "total_regions": len(region_records),
        "low_confidence_regions": sum(1 for r in region_records if r["low_confidence"]),
        "total_cells": total_cells,
        "low_confidence_cells": low_cells_total,
        "preprocessing": prepared.metadata(),
        "image": {
            "original_width": original_w,
            "original_height": original_h,
            "prepared_width": prepared_w,
            "prepared_height": prepared_h,
        },
        "regions": region_records,
        "blocks": block_records,
        "tables": table_records,
        "layout": layout,
        "layout_elements": list(layout_elements or []),
        "corrections": corrections,
        "warnings": list(warnings),
    }


def apply_cell_edits(metadata: dict[str, Any], edits: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Apply manual cell edits in place. Raises ValueError on invalid indices."""
    tables = metadata.get("tables")
    if not isinstance(tables, list):
        raise ValueError("This conversion has no editable OCR table cells.")
    updated: list[dict[str, Any]] = []
    threshold = float(metadata.get("confidence_threshold", 0.75))
    for edit in edits:
        t_idx = int(edit["table_index"])
        r_idx = int(edit["row"])
        c_idx = int(edit["column"])
        new_text = str(edit.get("text", ""))
        if t_idx < 0 or t_idx >= len(tables):
            raise ValueError(f"Table index {t_idx} is out of range.")
        table = tables[t_idx]
        rows = table.get("rows", [])
        if r_idx < 0 or r_idx >= len(rows):
            raise ValueError(f"Row {r_idx} is out of range for table {t_idx + 1}.")
        row = rows[r_idx]
        if c_idx < 0 or c_idx >= len(row):
            raise ValueError(f"Column {c_idx} is out of range for table {t_idx + 1}.")
        cell = row[c_idx]
        if not isinstance(cell, dict):
            raise ValueError("Cell metadata is invalid.")
        if cell.get("covered_by_merge"):
            raise ValueError(
                f"Cell row {r_idx + 1}, column {c_idx + 1} is covered by a merged cell; edit the merged origin cell instead."
            )
        previous = str(cell.get("text", ""))
        cell["text"] = new_text
        cell["reviewed"] = True
        cell["edited"] = new_text != str(cell.get("ocr_text", ""))
        conf = cell.get("confidence")
        conf_value = float(conf) if conf is not None else None
        # ``confidence``/``confidence_matrix`` keep the measured OCR confidence
        # so manual edits never inflate reported scores.
        cell["low_confidence"] = _low_confidence(conf_value, threshold)
        updated.append(
            {
                "table_index": t_idx,
                "row": r_idx,
                "column": c_idx,
                "previous_text": previous,
                "text": new_text,
                "reviewed": True,
            }
        )
    # Recompute the low-confidence cell totals from current metadata.
    low_total = 0
    for table in tables:
        low_count = 0
        for row in table.get("rows", []):
            for cell in row:
                if isinstance(cell, dict) and cell.get("low_confidence"):
                    low_count += 1
        table["low_confidence_cells"] = low_count
        low_total += low_count
    metadata["low_confidence_cells"] = low_total
    metadata.setdefault("review", {})
    metadata["review"].update(
        {
            "edited": any(
                bool(cell.get("edited", False))
                for table in tables
                for row in table.get("rows", [])
                for cell in row
                if isinstance(cell, dict)
            ),
            "reviewed_cells": sum(
                1
                for table in tables
                for row in table.get("rows", [])
                for cell in row
                if isinstance(cell, dict) and cell.get("reviewed")
            ),
        }
    )
    return updated


def public_ocr_metadata(metadata: dict[str, Any] | None, conversion_id: int | None = None) -> dict[str, Any] | None:
    """Return a copy safe for API responses (strips internal file references)."""
    if not isinstance(metadata, dict):
        return None
    public = copy.deepcopy(metadata)
    ref = public.pop("_source_image_reference", None)
    public.pop("_source_image_mime_type", None)
    if ref and conversion_id is not None:
        public["source_image_url"] = f"/api/converter/ocr-source-image/{conversion_id}"
    return public
