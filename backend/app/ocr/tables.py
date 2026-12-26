"""Table detection and extraction from images.

Two complementary strategies:
1. Grid-line detection with OpenCV morphology (bordered tables). Cells are
   cropped individually and each cell is OCR'd separately, so the resulting
   spreadsheet contains real per-cell values rather than the source image.
2. Text-alignment inference from OCR boxes (borderless tables) when no grid is
   found.
"""
from __future__ import annotations

import logging
import statistics
from dataclasses import dataclass, field

import cv2
import numpy as np

from app.ocr.engine import OCRLine, confidence_stats, ocr_manager
from app.ocr.layout import reading_order
from app.ocr.preprocess import enhance_cell

logger = logging.getLogger("smartreport.ocr")

MAX_GRID_CELLS = 400
MAX_GRID_ROWS = 120
MAX_GRID_COLS = 30


@dataclass
class TableGrid:
    bbox: tuple[int, int, int, int]  # x0, y0, x1, y1
    xs: list[int]
    ys: list[int]

    @property
    def n_rows(self) -> int:
        return max(0, len(self.ys) - 1)

    @property
    def n_cols(self) -> int:
        return max(0, len(self.xs) - 1)


@dataclass
class ExtractedTable:
    rows: list[list[str]]
    lines: list[OCRLine] = field(default_factory=list)
    source: str = "grid"  # grid | alignment
    bbox: tuple[float, float, float, float] = (0.0, 0.0, 0.0, 0.0)
    # Optional per-cell metadata parallel to ``rows``. Matrices are kept the
    # same shape as rows; empty cells have confidence None (not flagged).
    cell_confidences: list[list[float | None]] = field(default_factory=list)
    cell_ocr_texts: list[list[str]] = field(default_factory=list)
    cell_engine_texts: list[list[str]] = field(default_factory=list)
    cell_grammar_texts: list[list[str | None]] = field(default_factory=list)
    cell_reviewed: list[list[bool]] = field(default_factory=list)
    cell_edited: list[list[bool]] = field(default_factory=list)
    # Optional per-cell geometry. ``cell_boxes`` stores the page coordinate
    # rectangle for each origin cell (None for covered merged slots).
    # ``cell_spans`` stores (row_span, col_span) for origin cells and (0, 0)
    # for cells covered by a merged origin.
    cell_boxes: list[list[tuple[float, float, float, float] | None]] = field(default_factory=list)
    cell_spans: list[list[tuple[int, int] | None]] = field(default_factory=list)
    # Estimated horizontal alignment of the recognised content inside each cell
    # ("left" | "center" | "right") from text-box position relative to the cell.
    cell_alignments: list[list[str]] = field(default_factory=list)

    @property
    def non_empty_cells(self) -> int:
        return sum(1 for row in self.rows for cell in row if cell and cell.strip())

    @property
    def merged_cells(self) -> list[dict]:
        """List merged regions (origin row/column, spans and bounding box)."""
        self.ensure_metadata()
        merged: list[dict] = []
        for r, row in enumerate(self.cell_spans):
            for c, span in enumerate(row):
                if not span:
                    continue
                row_span, col_span = span
                if row_span > 1 or col_span > 1:
                    merged.append(
                        {
                            "row": r,
                            "column": c,
                            "row_span": row_span,
                            "col_span": col_span,
                            "bbox": self.cell_boxes[r][c] if self.cell_boxes else None,
                        }
                    )
        return merged

    def is_covered(self, row: int, column: int) -> bool:
        self.ensure_metadata()
        span = self.cell_spans[row][column]
        return span is not None and (span[0] == 0 or span[1] == 0)

    @property
    def confidence_matrix(self) -> list[list[float | None]]:
        self.ensure_metadata()
        return self.cell_confidences

    def low_confidence_cells(self, threshold: float | None = None) -> list[dict]:
        if threshold is None:
            from app.core.config import settings

            threshold = settings.ocr_min_confidence
        self.ensure_metadata()
        flagged: list[dict] = []
        for r, row in enumerate(self.rows):
            for c, value in enumerate(row):
                conf = self.cell_confidences[r][c]
                if value.strip() and conf is not None and conf < threshold:
                    flagged.append(
                        {
                            "row": r,
                            "column": c,
                            "confidence": conf,
                            "text": value,
                            "ocr_text": self.cell_ocr_texts[r][c],
                        }
                    )
        return flagged

    def ensure_metadata(self) -> None:
        """Keep per-cell metadata and geometry matrices aligned with ``rows``."""
        n_rows = len(self.rows)
        if n_rows == 0:
            for name in (
                "cell_confidences",
                "cell_ocr_texts",
                "cell_engine_texts",
                "cell_grammar_texts",
                "cell_reviewed",
                "cell_edited",
                "cell_boxes",
                "cell_spans",
                "cell_alignments",
            ):
                setattr(self, name, [])
            return

        lengths = [len(row) for row in self.rows]
        is_empty = {name: not getattr(self, name) for name in (
            "cell_confidences",
            "cell_ocr_texts",
            "cell_engine_texts",
            "cell_grammar_texts",
            "cell_reviewed",
            "cell_edited",
            "cell_boxes",
            "cell_spans",
            "cell_alignments",
        )}

        def _default(name: str, r: int, c: int) -> object:
            if name == "cell_confidences":
                return None
            if name == "cell_ocr_texts":
                return self.rows[r][c]
            if name == "cell_engine_texts":
                return None
            if name == "cell_grammar_texts":
                return None
            if name == "cell_reviewed":
                return False
            if name == "cell_edited":
                return False
            if name == "cell_boxes":
                return None
            if name == "cell_spans":
                return (1, 1)
            if name == "cell_alignments":
                return "left"
            return None

        for name in (
            "cell_confidences",
            "cell_ocr_texts",
            "cell_engine_texts",
            "cell_grammar_texts",
            "cell_reviewed",
            "cell_edited",
            "cell_boxes",
            "cell_spans",
            "cell_alignments",
        ):
            matrix = [] if is_empty[name] else getattr(self, name)
            matrix = list(matrix[:n_rows])
            for r in range(n_rows):
                row = list(matrix[r]) if r < len(matrix) else []
                for c in range(len(row), lengths[r]):
                    row.append(_default(name, r, c))
                # Preserve explicit entries (including None covered cells),
                # only trim columns beyond the row width.
                del row[lengths[r] :]
                if r < len(matrix):
                    matrix[r] = row
                else:
                    matrix.append(row)
            setattr(self, name, matrix)


def _clean_cell_text(text: str) -> str:
    text = text.strip()
    # Remove stray grid artifacts at cell edges.
    if text.startswith("|"):
        text = text.lstrip("|").strip()
    if text.endswith("|"):
        text = text.rstrip("|").strip()
    return text


def _cell_from_lines(cell_lines: list[OCRLine]) -> tuple[str, str, float | None]:
    """Return (restored OCR text, raw engine text, char-weighted confidence)."""
    ordered = reading_order(cell_lines)
    nonempty = [line for line in ordered if line.text and line.text.strip()]
    text = _clean_cell_text(" ".join(line.text.strip() for line in nonempty))
    raw = _clean_cell_text(
        " ".join(
            (line.raw_text if line.raw_text is not None else line.text).strip()
            for line in nonempty
        )
    )
    if not nonempty or not text:
        return "", raw, None
    avg, _low = confidence_stats(nonempty)
    return text, raw, float(avg)


def _infer_cell_alignment(
    cell_lines: list[OCRLine], bounds: tuple[float, float, float, float] | None
) -> str:
    """Estimate left/center/right alignment from text-box position in the cell."""
    if not cell_lines or bounds is None:
        return "left"
    x0, _y0, x1, _y1 = bounds
    cell_w = x1 - x0
    if cell_w <= 0:
        return "left"
    left = min(line.box[0] for line in cell_lines)
    right = max(line.box[2] for line in cell_lines)
    text_w = right - left
    center = (left + right) / 2.0
    cell_center = (x0 + x1) / 2.0
    if text_w <= cell_w * 0.6:
        if abs(center - cell_center) <= max(6.0, cell_w * 0.08):
            return "center"
        if (x1 - right) <= max(8.0, cell_w * 0.12) and (left - x0) >= cell_w * 0.18:
            return "right"
    return "left"


def _empty_cell_metadata() -> tuple[str, str, None, str | None, bool, bool]:
    return "", "", None, None, False, False


def _cluster_1d(values: list[float], tolerance: float) -> list[int]:
    if not values:
        return []
    ordered = sorted(values)
    groups: list[list[float]] = [[ordered[0]]]
    for value in ordered[1:]:
        if value - groups[-1][-1] <= tolerance:
            groups[-1].append(value)
        else:
            groups.append([value])
    centers = [sum(group) / len(group) for group in groups]
    # Merge centers that ended up too close after averaging.
    merged: list[float] = []
    for center in centers:
        if merged and center - merged[-1] < tolerance * 1.6:
            merged[-1] = (merged[-1] + center) / 2.0
        else:
            merged.append(center)
    return [int(round(center)) for center in merged]


def _iou(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> float:
    ax0, ay0, ax1, ay1 = a
    bx0, by0, bx1, by1 = b
    ix0, iy0 = max(ax0, bx0), max(ay0, by0)
    ix1, iy1 = min(ax1, bx1), min(ay1, by1)
    if ix1 <= ix0 or iy1 <= iy0:
        return 0.0
    inter = (ix1 - ix0) * (iy1 - iy0)
    area_a = max(1.0, (ax1 - ax0) * (ay1 - ay0))
    area_b = max(1.0, (bx1 - bx0) * (by1 - by0))
    return inter / (area_a + area_b - inter)


def _grid_line_masks(gray: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Return morphological horizontal/vertical line masks for a table image."""
    h, w = gray.shape[:2]
    blur = cv2.GaussianBlur(gray, (3, 3), 0)
    thresh = cv2.adaptiveThreshold(
        blur, 255, cv2.ADAPTIVE_THRESH_MEAN_C, cv2.THRESH_BINARY_INV, 25, 10
    )
    h_len = max(25, w // 25)
    v_len = max(25, h // 25)
    h_kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (h_len, 1))
    v_kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (1, v_len))
    horizontal = cv2.morphologyEx(thresh, cv2.MORPH_OPEN, h_kernel, iterations=1)
    vertical = cv2.morphologyEx(thresh, cv2.MORPH_OPEN, v_kernel, iterations=1)
    horizontal = cv2.dilate(horizontal, np.ones((1, 3), np.uint8), iterations=1)
    vertical = cv2.dilate(vertical, np.ones((3, 1), np.uint8), iterations=1)
    return horizontal, vertical


def _detect_grid_spans(gray: np.ndarray, grid: TableGrid) -> list[list[tuple[int, int]]]:
    """Detect merged cells by finding missing internal separator segments.

    Returns a matrix shaped (rows, cols) where each origin cell holds
    (row_span, col_span) and each covered slot holds (0, 0). Only rectangular
    merges are accepted; ambiguous L-shaped components fall back to 1x1 cells.
    """
    n_rows, n_cols = grid.n_rows, grid.n_cols
    spans: list[list[tuple[int, int]]] = [[(1, 1) for _ in range(n_cols)] for _ in range(n_rows)]
    if n_rows < 1 or n_cols < 1:
        return spans
    h_img, w_img = gray.shape[:2]
    blur = cv2.GaussianBlur(gray, (3, 3), 0)
    try:
        ink = cv2.adaptiveThreshold(
            blur, 255, cv2.ADAPTIVE_THRESH_MEAN_C, cv2.THRESH_BINARY_INV, 25, 10
        )
    except cv2.error:
        return spans
    tol = max(3, int(round(min(h_img, w_img) * 0.003)))

    def _v_present(row: int, boundary_index: int) -> bool:
        x = int(grid.xs[boundary_index])
        y0, y1 = int(grid.ys[row]), int(grid.ys[row + 1])
        margin = max(2, int((y1 - y0) * 0.2))
        ya, yb = max(0, y0 + margin), min(h_img, y1 - margin)
        xa, xb = max(0, x - tol), min(w_img, x + tol + 1)
        if yb <= ya or xb <= xa:
            return True
        band = ink[ya:yb, xa:xb] > 0
        return float(band.any(axis=1).mean()) >= 0.6

    def _h_present(row_boundary: int, col: int) -> bool:
        y = int(grid.ys[row_boundary])
        x0, x1 = int(grid.xs[col]), int(grid.xs[col + 1])
        margin = max(2, int((x1 - x0) * 0.2))
        xa, xb = max(0, x0 + margin), min(w_img, x1 - margin)
        ya, yb = max(0, y - tol), min(h_img, y + tol + 1)
        if xb <= xa or yb <= ya:
            return True
        band = ink[ya:yb, xa:xb] > 0
        return float(band.any(axis=0).mean()) >= 0.6

    parent = list(range(n_rows * n_cols))

    def find(a: int) -> int:
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    for r in range(n_rows):
        for c in range(n_cols):
            idx = r * n_cols + c
            if c + 1 < n_cols and not _v_present(r, c + 1):
                union(idx, idx + 1)
            if r + 1 < n_rows and not _h_present(r + 1, c):
                union(idx, idx + n_cols)

    components: dict[int, list[tuple[int, int]]] = {}
    for r in range(n_rows):
        for c in range(n_cols):
            components.setdefault(find(r * n_cols + c), []).append((r, c))

    for cells in components.values():
        if len(cells) <= 1:
            continue
        rs = [r for r, _c in cells]
        cs = [c for _r, c in cells]
        r0, r1, c0, c1 = min(rs), max(rs), min(cs), max(cs)
        rect_cells = {(r, c) for r in range(r0, r1 + 1) for c in range(c0, c1 + 1)}
        if rect_cells != set(cells):
            logger.debug("Ignoring non-rectangular merged cell component at %s", (r0, c0))
            continue
        r_span, c_span = r1 - r0 + 1, c1 - c0 + 1
        for r, c in cells:
            if (r, c) == (r0, c0):
                spans[r][c] = (r_span, c_span)
            else:
                spans[r][c] = (0, 0)
    return spans


def detect_table_grids(img_rgb: np.ndarray) -> list[TableGrid]:
    """Detect bordered tables and return their row/column boundary coordinates."""
    if img_rgb is None or img_rgb.size == 0:
        return []
    if img_rgb.ndim == 2:
        gray = img_rgb
    else:
        gray = cv2.cvtColor(img_rgb, cv2.COLOR_RGB2GRAY)
    h, w = gray.shape[:2]
    if min(h, w) < 60:
        return []

    horizontal, vertical = _grid_line_masks(gray)
    intersections = cv2.bitwise_and(horizontal, vertical)
    intersections = cv2.dilate(intersections, np.ones((3, 3), np.uint8), iterations=1)
    count, _labels, stats, centroids = cv2.connectedComponentsWithStats(intersections, connectivity=8)
    points: list[tuple[float, float]] = []
    for i in range(1, count):
        if stats[i, cv2.CC_STAT_AREA] >= 2:
            points.append((float(centroids[i][0]), float(centroids[i][1])))
    if len(points) < 4:
        return []

    combined = cv2.bitwise_or(horizontal, vertical)
    bridge = max(9, int(min(h, w) * 0.012)) | 1
    merged = cv2.dilate(combined, np.ones((bridge, bridge), np.uint8), iterations=1)
    contours, _hierarchy = cv2.findContours(merged, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)

    tolerance = max(7.0, min(h, w) * 0.012)
    grids: list[TableGrid] = []
    for contour in contours:
        rx, ry, rw, rh = cv2.boundingRect(contour)
        if rw < max(30, w * 0.06) or rh < max(20, h * 0.025):
            continue
        region_points = [
            (px, py)
            for px, py in points
            if rx - 6 <= px <= rx + rw + 6 and ry - 6 <= py <= ry + rh + 6
        ]
        if len(region_points) < 4:
            continue
        xs = _cluster_1d([p[0] for p in region_points], tolerance)
        ys = _cluster_1d([p[1] for p in region_points], tolerance)
        if len(xs) < 2 or len(ys) < 2:
            continue
        n_rows = len(ys) - 1
        n_cols = len(xs) - 1
        if n_rows * n_cols < 2:
            continue
        if n_rows > MAX_GRID_ROWS or n_cols > MAX_GRID_COLS or n_rows * n_cols > MAX_GRID_CELLS:
            continue
        if min(np.diff(xs)) < 10 or min(np.diff(ys)) < 8:
            continue
        cell_area = (xs[-1] - xs[0]) * (ys[-1] - ys[0])
        if cell_area < (w * h) * 0.004:
            continue
        grids.append(TableGrid(bbox=(xs[0], ys[0], xs[-1], ys[-1]), xs=xs, ys=ys))

    grids.sort(key=lambda g: (g.bbox[1], g.bbox[0]))
    deduped: list[TableGrid] = []
    for grid in grids:
        if any(_iou(grid.bbox, other.bbox) > 0.6 for other in deduped):
            continue
        deduped.append(grid)
    return deduped


def extract_grid_table(img_rgb: np.ndarray, grid: TableGrid) -> ExtractedTable:
    """OCR every cell of a bordered table separately.

    Empty cells and empty rows inside the detected grid are preserved so table
    structure is not silently discarded. Merged cells (missing internal
    separators) are OCR'd once over the merged region and stored as spans.
    """
    if grid.n_rows * grid.n_cols > MAX_GRID_CELLS:
        raise ValueError("Table has too many cells for OCR.")
    height, width = img_rgb.shape[:2]
    inset = 4
    gray = cv2.cvtColor(img_rgb, cv2.COLOR_RGB2GRAY) if img_rgb.ndim == 3 else img_rgb
    spans = _detect_grid_spans(gray, grid)
    rows: list[list[str]] = []
    confidences: list[list[float | None]] = []
    ocr_texts: list[list[str]] = []
    engine_texts: list[list[str]] = []
    grammar_texts: list[list[str | None]] = []
    reviewed: list[list[bool]] = []
    edited: list[list[bool]] = []
    boxes: list[list[tuple[float, float, float, float] | None]] = []
    alignments: list[list[str]] = []
    all_lines: list[OCRLine] = []
    for r in range(grid.n_rows):
        row_values: list[str] = []
        row_conf: list[float | None] = []
        row_ocr: list[str] = []
        row_engine: list[str] = []
        row_grammar: list[str | None] = []
        row_reviewed: list[bool] = []
        row_edited: list[bool] = []
        row_boxes: list[tuple[float, float, float, float] | None] = []
        row_align: list[str] = []
        for c in range(grid.n_cols):
            row_span, col_span = spans[r][c]
            if row_span == 0 or col_span == 0:
                # Slot covered by a merged origin cell.
                row_values.append("")
                row_conf.append(None)
                row_ocr.append("")
                row_engine.append("")
                row_grammar.append(None)
                row_reviewed.append(False)
                row_edited.append(False)
                row_boxes.append(None)
                row_align.append("left")
                continue
            c_end = min(grid.n_cols - 1, c + col_span - 1)
            r_end = min(grid.n_rows - 1, r + row_span - 1)
            cell_bounds = (
                float(grid.xs[c]),
                float(grid.ys[r]),
                float(grid.xs[c_end + 1]),
                float(grid.ys[r_end + 1]),
            )
            row_boxes.append(cell_bounds)
            x0 = max(0, int(grid.xs[c] + inset))
            x1 = min(width, int(grid.xs[c_end + 1] - inset))
            y0 = max(0, int(grid.ys[r] + inset))
            y1 = min(height, int(grid.ys[r_end + 1] - inset))
            if x1 - x0 < 4 or y1 - y0 < 4:
                row_values.append("")
                row_conf.append(None)
                row_ocr.append("")
                row_engine.append("")
                row_grammar.append(None)
                row_reviewed.append(False)
                row_edited.append(False)
                row_align.append("left")
                continue
            crop = img_rgb[y0:y1, x0:x1]
            crop_gray = crop if crop.ndim == 2 else cv2.cvtColor(crop, cv2.COLOR_RGB2GRAY)
            if float(crop_gray.mean()) > 248.0 and float(crop_gray.std()) < 4.0:
                row_values.append("")
                row_conf.append(None)
                row_ocr.append("")
                row_engine.append("")
                row_grammar.append(None)
                row_reviewed.append(False)
                row_edited.append(False)
                row_align.append("left")
                continue
            prepared = enhance_cell(crop)
            cell_lines = ocr_manager.recognize(prepared)
            # Shift crop-local OCR boxes into full-image coordinates so region
            # overlays/review coordinates are meaningful across the page.
            shifted = [
                OCRLine(
                    text=line.text,
                    confidence=float(line.confidence),
                    box=(
                        float(line.box[0] + x0),
                        float(line.box[1] + y0),
                        float(line.box[2] + x0),
                        float(line.box[3] + y0),
                    ),
                    raw_text=line.raw_text,
                )
                for line in cell_lines
            ]
            all_lines.extend(shifted)
            text, raw, conf = _cell_from_lines(shifted)
            row_values.append(text)
            row_conf.append(conf)
            row_ocr.append(text)
            row_engine.append(raw)
            row_grammar.append(None)
            row_reviewed.append(False)
            row_edited.append(False)
            row_align.append(_infer_cell_alignment(shifted, cell_bounds))
        rows.append(row_values)
        confidences.append(row_conf)
        ocr_texts.append(row_ocr)
        engine_texts.append(row_engine)
        grammar_texts.append(row_grammar)
        reviewed.append(row_reviewed)
        edited.append(row_edited)
        boxes.append(row_boxes)
        alignments.append(row_align)
    # Do not trim trailing empty rows/cells: blank rows are part of the table
    # structure (e.g. paper forms and maintenance registers).
    return ExtractedTable(
        rows=rows,
        lines=all_lines,
        source="grid",
        bbox=(float(grid.xs[0]), float(grid.ys[0]), float(grid.xs[-1]), float(grid.ys[-1])),
        cell_confidences=confidences,
        cell_ocr_texts=ocr_texts,
        cell_engine_texts=engine_texts,
        cell_grammar_texts=grammar_texts,
        cell_reviewed=reviewed,
        cell_edited=edited,
        cell_boxes=boxes,
        cell_spans=spans,
        cell_alignments=alignments,
    )


def table_from_ocr_lines(lines: list[OCRLine]) -> ExtractedTable | None:
    """Infer a table matrix from aligned OCR text boxes (borderless tables)."""
    usable = [line for line in lines if line.text and line.text.strip()]
    if len(usable) < 4:
        return None
    heights = [line.height for line in usable if line.height > 0]
    median_h = float(statistics.median(heights)) if heights else 12.0

    ordered = sorted(usable, key=lambda line: (line.cy, line.box[0]))
    row_tol = max(5.0, median_h * 0.6)
    row_groups: list[list[OCRLine]] = []
    current: list[OCRLine] = []
    anchor: float | None = None
    for line in ordered:
        if anchor is None or abs(line.cy - anchor) <= row_tol:
            current.append(line)
            if anchor is None:
                anchor = line.cy
        else:
            row_groups.append(current)
            current = [line]
            anchor = line.cy
    if current:
        row_groups.append(current)
    if len(row_groups) < 2:
        return None

    col_tolerance = max(8.0, median_h * 1.15)
    col_centers = _cluster_1d([line.cx for line in usable], col_tolerance)
    if len(col_centers) < 2:
        return None
    if len(col_centers) > 30:
        return None

    matrix: list[list[str]] = []
    conf_matrix: list[list[float | None]] = []
    ocr_matrix: list[list[str]] = []
    engine_matrix: list[list[str]] = []
    grammar_matrix: list[list[str | None]] = []
    reviewed_matrix: list[list[bool]] = []
    edited_matrix: list[list[bool]] = []
    box_matrix: list[list[tuple[float, float, float, float] | None]] = []
    span_matrix: list[list[tuple[int, int] | None]] = []
    align_matrix: list[list[str]] = []
    for group in row_groups:
        cells: list[list[OCRLine]] = [[] for _ in col_centers]
        for line in group:
            col_idx = min(range(len(col_centers)), key=lambda i: abs(line.cx - col_centers[i]))
            cells[col_idx].append(line)
        row_values: list[str] = []
        row_conf: list[float | None] = []
        row_ocr: list[str] = []
        row_engine: list[str] = []
        row_grammar: list[str | None] = []
        row_reviewed: list[bool] = []
        row_edited: list[bool] = []
        row_boxes: list[tuple[float, float, float, float] | None] = []
        row_spans: list[tuple[int, int] | None] = []
        row_align: list[str] = []
        for col_lines in cells:
            text, raw, conf = _cell_from_lines(col_lines)
            row_values.append(text)
            row_conf.append(conf)
            row_ocr.append(text)
            row_engine.append(raw)
            row_grammar.append(None)
            row_reviewed.append(False)
            row_edited.append(False)
            row_spans.append((1, 1))
            row_align.append("left")
            if col_lines:
                row_boxes.append(
                    (
                        min(line.box[0] for line in col_lines),
                        min(line.box[1] for line in col_lines),
                        max(line.box[2] for line in col_lines),
                        max(line.box[3] for line in col_lines),
                    )
                )
            else:
                row_boxes.append(None)
        if any(value.strip() for value in row_values):
            matrix.append(row_values)
            conf_matrix.append(row_conf)
            ocr_matrix.append(row_ocr)
            engine_matrix.append(row_engine)
            grammar_matrix.append(row_grammar)
            reviewed_matrix.append(row_reviewed)
            edited_matrix.append(row_edited)
            box_matrix.append(row_boxes)
            span_matrix.append(row_spans)
            align_matrix.append(row_align)
    if len(matrix) < 2:
        return None

    non_empty = sum(1 for row in matrix for cell in row if cell.strip())
    non_empty_cols = sum(
        1 for c in range(len(col_centers)) if any(row[c].strip() for row in matrix)
    )
    if non_empty < 4 or non_empty_cols < 2:
        return None

    # Reject ordinary paragraphs: a borderless table needs several rows that each
    # contain multiple cells, and at least two columns that recur across rows.
    row_cell_counts = [sum(1 for cell in row if cell.strip()) for row in matrix]
    multi_cell_rows = sum(1 for count in row_cell_counts if count >= 2)
    if multi_cell_rows < 2 or multi_cell_rows < len(matrix) - 1:
        return None
    tall_columns = sum(
        1
        for c in range(len(col_centers))
        if sum(1 for row in matrix if row[c].strip()) >= 2
    )
    if tall_columns < 2:
        return None
    # Every row must actually look like tabular data (not a long sentence fragment
    # with a stray second column). At least half the filled cells should be short.
    filled_cells = [cell.strip() for row in matrix for cell in row if cell.strip()]
    short_cells = sum(1 for cell in filled_cells if len(cell) <= 80)
    if short_cells / max(1, len(filled_cells)) < 0.8:
        return None

    # Drop columns that are completely empty at the right edge.
    while matrix and all(not row[-1].strip() for row in matrix):
        for row in matrix:
            row.pop()
        for mat in (
            conf_matrix,
            ocr_matrix,
            engine_matrix,
            grammar_matrix,
            reviewed_matrix,
            edited_matrix,
            box_matrix,
            span_matrix,
            align_matrix,
        ):
            for row in mat:
                row.pop()
        if not matrix[0]:
            return None
    xs0 = min(line.box[0] for line in usable)
    ys0 = min(line.box[1] for line in usable)
    xs1 = max(line.box[2] for line in usable)
    ys1 = max(line.box[3] for line in usable)
    return ExtractedTable(
        rows=matrix,
        lines=usable,
        source="alignment",
        bbox=(xs0, ys0, xs1, ys1),
        cell_confidences=conf_matrix,
        cell_ocr_texts=ocr_matrix,
        cell_engine_texts=engine_matrix,
        cell_grammar_texts=grammar_matrix,
        cell_reviewed=reviewed_matrix,
        cell_edited=edited_matrix,
        cell_boxes=box_matrix,
        cell_spans=span_matrix,
        cell_alignments=align_matrix,
    )
