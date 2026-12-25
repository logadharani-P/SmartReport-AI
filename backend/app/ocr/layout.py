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
        _weight=weight,
    )


def _merge_line(block: TextBlock, text: str, line: OCRLine, bottom: float) -> None:
    weight = max(1, len(text))
    total = block._weight + weight
    block.confidence = (block.confidence * block._weight + float(line.confidence) * weight) / total
    block._weight = total
    block.text = f"{block.text} {text}"
    block.last_bottom = bottom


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
            and height_ratio >= 1.12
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
