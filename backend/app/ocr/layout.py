"""Reading-order and paragraph reconstruction from OCR lines."""
from __future__ import annotations

import re
import statistics
from dataclasses import dataclass

from app.ocr.engine import OCRLine

_BULLET_RE = re.compile(r"^[•●▪◦‣·\-*–—]\s*")
_NUMBERED_RE = re.compile(r"^\(?\d{1,2}[.)]\s*")
_TERMINAL = (".", "?", "!", ":")


@dataclass
class TextBlock:
    kind: str  # heading1 | heading2 | paragraph | bullet | numbered
    text: str
    y: float
    x: float
    height: float
    last_bottom: float = 0.0
    confidence: float = 0.0
    ocr_text: str = ""
    bbox: tuple[float, float, float, float] | None = None
    _weight: int = 0  # character weight used for confidence averaging


def _median_height(lines: list[OCRLine]) -> float:
    heights = [line.height for line in lines if line.height > 0]
    return float(statistics.median(heights)) if heights else 12.0


def reading_order(lines: list[OCRLine]) -> list[OCRLine]:
    """Sort OCR lines top-to-bottom, left-to-right with row grouping."""
    usable = [line for line in lines if line.text and line.text.strip()]
    if not usable:
        return []
    median_h = _median_height(usable)
    row_tol = max(6.0, median_h * 0.6)
    by_y = sorted(usable, key=lambda line: (line.cy, line.box[0]))
    rows: list[list[OCRLine]] = []
    current: list[OCRLine] = []
    anchor_cy: float | None = None
    for line in by_y:
        if anchor_cy is None or abs(line.cy - anchor_cy) <= row_tol:
            current.append(line)
            if anchor_cy is None:
                anchor_cy = line.cy
        else:
            rows.append(current)
            current = [line]
            anchor_cy = line.cy
    if current:
        rows.append(current)
    ordered: list[OCRLine] = []
    for row in rows:
        ordered.extend(sorted(row, key=lambda line: line.box[0]))
    return ordered


def _new_block(kind: str, text: str, line: OCRLine, top: float, bottom: float) -> TextBlock:
    weight = max(1, len(text))
    return TextBlock(
        kind=kind,
        text=text,
        y=top,
        x=line.box[0],
        height=line.height,
        last_bottom=bottom,
        confidence=max(0.0, min(1.0, float(line.confidence))),
        bbox=(float(line.box[0]), float(line.box[1]), float(line.box[2]), float(line.box[3])),
        _weight=weight,
    )


def _merge_line(block: TextBlock, text: str, line: OCRLine, bottom: float) -> None:
    weight = max(1, len(text))
    total = block._weight + weight
    block.confidence = (block.confidence * block._weight + float(line.confidence) * weight) / total
    block._weight = total
    block.text = f"{block.text} {text}"
    block.last_bottom = bottom
    if block.bbox is None:
        block.bbox = (
            float(line.box[0]),
            float(line.box[1]),
            float(line.box[2]),
            float(line.box[3]),
        )
    else:
        bx0, by0, bx1, by1 = block.bbox
        block.bbox = (
            min(bx0, float(line.box[0])),
            min(by0, float(line.box[1])),
            max(bx1, float(line.box[2])),
            max(by1, float(line.box[3])),
        )


def lines_to_blocks(lines: list[OCRLine]) -> list[TextBlock]:
    """Group OCR lines into headings, paragraphs and list items."""
    ordered = reading_order(lines)
    if not ordered:
        return []
    median_h = _median_height(ordered)
    blocks: list[TextBlock] = []
    for idx, line in enumerate(ordered):
        text = " ".join(line.text.split())
        if not text:
            continue
        top = float(line.box[1])
        bottom = float(line.box[3])
        height = line.height
        height_ratio = height / max(1.0, median_h)

        bullet = _BULLET_RE.match(text)
        numbered = _NUMBERED_RE.match(text)
        if bullet:
            content = text[bullet.end() :].strip()
            if content:
                blocks.append(_new_block("bullet", content, line, top, bottom))
            continue
        if numbered:
            content = text[numbered.end() :].strip()
            if content:
                blocks.append(_new_block("numbered", content, line, top, bottom))
            continue

        # Heading detection: significantly larger glyph boxes.
        if height_ratio >= 1.35 and len(text) <= 110:
            level = 1 if height_ratio >= 1.75 else 2
            blocks.append(_new_block(f"heading{level}", text, line, top, bottom))
            continue
        if (
            idx == 0
            and height_ratio >= 1.05
            and len(text) <= 95
            and not text.endswith(_TERMINAL)
        ):
            blocks.append(_new_block("heading1", text, line, top, bottom))
            continue

        # Wrapped continuation of a list item.
        if blocks and blocks[-1].kind in ("bullet", "numbered"):
            gap = top - blocks[-1].last_bottom
            if -median_h * 0.3 <= gap <= median_h * 0.65 and len(text) > 1:
                _merge_line(blocks[-1], text, line, bottom)
                continue

        # Merge wrapped lines into the current paragraph.
        if blocks and blocks[-1].kind == "paragraph":
            gap = top - blocks[-1].last_bottom
            if -median_h * 0.35 <= gap <= median_h * 0.8:
                _merge_line(blocks[-1], text, line, bottom)
                continue

        blocks.append(_new_block("paragraph", text, line, top, bottom))

    # A short first line that does not end like a sentence is almost always a title.
    if (
        len(blocks) >= 2
        and blocks[0].kind == "paragraph"
        and len(blocks[0].text) <= 80
        and not blocks[0].text.endswith(_TERMINAL)
    ):
        blocks[0].kind = "heading1"
    return blocks


def blocks_to_text(blocks: list[TextBlock]) -> str:
    chunks: list[str] = []
    list_buffer: list[str] = []
    number_counter = 0

    def flush_list() -> None:
        nonlocal list_buffer, number_counter
        if list_buffer:
            chunks.append("\n".join(list_buffer))
            list_buffer = []
        number_counter = 0

    for block in blocks:
        if block.kind == "bullet":
            list_buffer.append(f"• {block.text}")
        elif block.kind == "numbered":
            number_counter += 1
            list_buffer.append(f"{number_counter}. {block.text}")
        else:
            flush_list()
            chunks.append(block.text)
    flush_list()
    return "\n\n".join(chunks).strip()


def _union_box(boxes: list[tuple[float, float, float, float]]) -> tuple[float, float, float, float]:
    return (
        min(b[0] for b in boxes),
        min(b[1] for b in boxes),
        max(b[2] for b in boxes),
        max(b[3] for b in boxes),
    )


def detect_unlabeled_regions(
    image_rgb: Any,
    regions: list[OCRLine],
    tables: list[Any],
    *,
    max_regions: int = 12,
) -> list[dict[str, Any]]:
    """Find significant ink clusters not covered by recognised text or tables.

    This is a conservative classical-CV heuristic (not a handwriting classifier).
    It preserves areas such as signatures, stamps, handwritten notes missed by
    OCR or embedded graphics as layout metadata so they are not silently lost.
    """
    import cv2
    import numpy as np

    if image_rgb is None or getattr(image_rgb, "size", 0) == 0:
        return []
    if image_rgb.ndim == 2:
        gray = image_rgb
    elif image_rgb.shape[2] == 4:
        gray = cv2.cvtColor(image_rgb, cv2.COLOR_RGBA2GRAY)
    else:
        gray = cv2.cvtColor(image_rgb, cv2.COLOR_RGB2GRAY)
    h, w = gray.shape[:2]
    if min(h, w) < 60:
        return []
    # Work at a bounded resolution so large photos stay fast.
    scale = min(1.0, 1600.0 / float(max(h, w)))
    sw, sh = max(1, int(round(w * scale))), max(1, int(round(h * scale)))
    work = cv2.resize(gray, (sw, sh), interpolation=cv2.INTER_AREA) if scale < 1.0 else gray
    try:
        blur = cv2.GaussianBlur(work, (3, 3), 0)
        binary = cv2.threshold(blur, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)[1]
    except cv2.error:
        return []
    # Remove tiny speckle, then ignore large dark page backgrounds connected
    # to the image border (for example a light page photographed on a dark
    # desk): they are background, not document ink, and would otherwise be
    # mislabelled as a non-text region. This runs before the thin border
    # itself is cleared so the background component is still border-connected.
    binary = cv2.morphologyEx(binary, cv2.MORPH_OPEN, np.ones((2, 2), np.uint8), iterations=1)
    binary_work = (binary > 0).astype(np.uint8)
    if binary_work.any():
        num_labels, labels, stats, _centroids = cv2.connectedComponentsWithStats(binary_work, connectivity=8)
        if num_labels > 1:
            border_labels = set(labels[0, :].tolist()) | set(labels[-1, :].tolist())
            border_labels |= set(labels[:, 0].tolist()) | set(labels[:, -1].tolist())
            border_labels.discard(0)
            min_background_area = 0.02 * sw * sh
            for label in border_labels:
                if stats[label, cv2.CC_STAT_AREA] >= min_background_area:
                    binary[labels == label] = 0
    margin_x, margin_y = max(2, int(sw * 0.008)), max(2, int(sh * 0.008))
    binary[:margin_y, :] = 0
    binary[-margin_y:, :] = 0
    binary[:, :margin_x] = 0
    binary[:, -margin_x:] = 0

    def _mask_box(box: tuple[float, float, float, float], pad: float) -> None:
        x0 = max(0, int((box[0] - pad) * scale))
        y0 = max(0, int((box[1] - pad) * scale))
        x1 = min(sw, int((box[2] + pad) * scale) + 1)
        y1 = min(sh, int((box[3] + pad) * scale) + 1)
        if x1 > x0 and y1 > y0:
            binary[y0:y1, x0:x1] = 0

    for line in regions:
        pad = max(4.0, float(line.height) * 0.35)
        _mask_box(tuple(line.box), pad)
    for table in tables:
        bbox = getattr(table, "bbox", None)
        if bbox:
            _mask_box(tuple(bbox), 6.0)

    remaining_ink = int((binary > 0).sum())
    if remaining_ink < max(40, int(sw * sh * 0.0004)):
        return []

    # Group nearby strokes into regions.
    kernel_size = max(9, int(round(min(sw, sh) * 0.014)))
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (kernel_size, kernel_size))
    grouped = cv2.dilate(binary, kernel, iterations=1)
    contours, _hierarchy = cv2.findContours(grouped, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    found: list[dict[str, Any]] = []
    for contour in contours:
        gx, gy, gw, gh = cv2.boundingRect(contour)
        # Refine to actual ink bounds inside the grouped contour.
        roi = binary[gy : gy + gh, gx : gx + gw]
        ys, xs = np.nonzero(roi)
        if xs.size == 0:
            continue
        ix0, ix1 = int(xs.min()), int(xs.max())
        iy0, iy1 = int(ys.min()), int(ys.max())
        bx0 = (gx + ix0) / scale
        by0 = (gy + iy0) / scale
        bx1 = (gx + ix1 + 1) / scale
        by1 = (gy + iy1 + 1) / scale
        bw, bh = bx1 - bx0, by1 - by0
        if bw <= 1 or bh <= 1:
            continue
        bbox_area = bw * bh
        page_area = float(w * h)
        if bbox_area < page_area * 0.0008:
            continue
        ink_pixels = float(xs.size) / (scale * scale)
        if ink_pixels < page_area * 0.00025:
            continue
        # Ignore isolated thin rules/lines (e.g. underlines, form rules): they
        # are preserved in the source image and not meaningful regions.
        if bw > w * 0.35 and bh < max(8.0, h * 0.01):
            continue
        if bh > h * 0.35 and bw < max(8.0, w * 0.01):
            continue
        density = min(1.0, ink_pixels / max(1.0, bbox_area))
        if density > 0.35 and bw > w * 0.12 and bh > h * 0.08:
            kind = "non_text"
            method = "large_dense_ink_region"
        elif (
            by0 >= h * 0.45
            and bh <= h * 0.16
            and bw >= bh * 1.6
            and density <= 0.5
        ):
            kind = "signature"
            method = "lower_page_sparse_elongated_strokes"
        elif bh <= h * 0.10 and bw <= w * 0.75 and density <= 0.45:
            kind = "handwriting_region"
            method = "unlabeled_text_like_ink_heuristic"
        else:
            kind = "non_text"
            method = "unlabeled_ink_region"
        found.append(
            {
                "kind": kind,
                "bbox": [round(bx0, 1), round(by0, 1), round(bx1, 1), round(by1, 1)],
                "ink_ratio": round(density, 3),
                "method": method,
                "note": "Heuristic classical-CV region detection; not handwriting recognition.",
            }
        )
    found.sort(key=lambda item: (item["bbox"][1], item["bbox"][0]))
    return found[:max_regions]


def build_layout_elements(
    blocks: list[TextBlock],
    tables: list[Any],
    unlabeled_regions: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Build a unified, serialisable page-layout element list."""
    elements: list[dict[str, Any]] = []
    for idx, block in enumerate(blocks):
        kind = (
            "heading"
            if block.kind.startswith("heading")
            else ("list_item" if block.kind in ("bullet", "numbered") else "paragraph")
        )
        bbox = block.bbox or (block.x, block.y, block.x, block.last_bottom or block.y + block.height)
        elements.append(
            {
                "id": f"block-{idx}",
                "kind": kind,
                "subtype": block.kind,
                "block_index": idx,
                "bbox": [round(float(v), 1) for v in bbox],
                "confidence": round(float(block.confidence), 4),
                "method": "ocr_layout",
            }
        )
    for idx, table in enumerate(tables):
        bbox = getattr(table, "bbox", (0.0, 0.0, 0.0, 0.0))
        rows = getattr(table, "rows", [])
        table.ensure_metadata() if hasattr(table, "ensure_metadata") else None
        spans = getattr(table, "cell_spans", []) or []
        merged = sum(
            1
            for row in spans
            for span in row
            if span and (span[0] > 1 or span[1] > 1)
        )
        columns = max((len(r) for r in rows), default=0)
        elements.append(
            {
                "id": f"table-{idx}",
                "kind": "table",
                "table_index": idx,
                "bbox": [round(float(v), 1) for v in bbox],
                "rows": len(rows),
                "columns": columns,
                "merged_cells": merged,
                "source": str(getattr(table, "source", "grid")),
                "method": "grid_analysis" if getattr(table, "source", "grid") == "grid" else "text_alignment",
            }
        )
    for idx, region in enumerate(unlabeled_regions):
        elements.append(
            {
                "id": f"region-{idx}",
                "kind": region.get("kind", "non_text"),
                "bbox": region.get("bbox", [0.0, 0.0, 0.0, 0.0]),
                "ink_ratio": region.get("ink_ratio"),
                "method": region.get("method", "unlabeled_ink_heuristic"),
                "note": region.get("note", ""),
            }
        )
    elements.sort(key=lambda item: (item["bbox"][1], item["bbox"][0]))
    return elements
