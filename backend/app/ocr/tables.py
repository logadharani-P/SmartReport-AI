"""Table detection and extraction from images.

Two complementary strategies:
1. Grid-line detection with OpenCV morphology (bordered tables). Cells are
   cropped individually and each cell is OCR'd separately, so the resulting
   spreadsheet contains real per-cell values rather than the source image.
2. Text-alignment inference from OCR boxes (borderless tables) when no grid is
   found.
"""
from __future__ import annotations

import statistics
from dataclasses import dataclass, field

import cv2
import numpy as np

from app.ocr.engine import OCRLine, confidence_stats, ocr_manager
from app.ocr.layout import reading_order
from app.ocr.preprocess import enhance_cell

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

    @property
    def non_empty_cells(self) -> int:
        return sum(1 for row in self.rows for cell in row if cell and cell.strip())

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
        """Keep per-cell metadata matrices aligned with ``rows``."""
        n_rows = len(self.rows)
        n_cols = max((len(row) for row in self.rows), default=0)
        while len(self.cell_confidences) < n_rows:
            self.cell_confidences.append([None] * len(self.rows[len(self.cell_confidences)]))
        for r, row in enumerate(self.rows):
            while len(self.cell_confidences[r]) < len(row):
                self.cell_confidences[r].append(None)
            if not self.cell_ocr_texts:
                self.cell_ocr_texts = [[value for value in row] for row in self.rows]
            while len(self.cell_ocr_texts) <= r:
                self.cell_ocr_texts.append(list(row))
            while len(self.cell_ocr_texts[r]) < len(row):
                self.cell_ocr_texts[r].append(row[len(self.cell_ocr_texts[r])])
            while len(self.cell_engine_texts) <= r:
                self.cell_engine_texts.append([None] * len(row))
            while len(self.cell_engine_texts[r]) < len(row):
                self.cell_engine_texts[r].append(None)
            while len(self.cell_grammar_texts) <= r:
                self.cell_grammar_texts.append([None] * len(row))
            while len(self.cell_grammar_texts[r]) < len(row):
                self.cell_grammar_texts[r].append(None)
            while len(self.cell_reviewed) <= r:
                self.cell_reviewed.append([False] * len(row))
            while len(self.cell_reviewed[r]) < len(row):
                self.cell_reviewed[r].append(False)
            while len(self.cell_edited) <= r:
                self.cell_edited.append([False] * len(row))
            while len(self.cell_edited[r]) < len(row):
                self.cell_edited[r].append(False)
        # Trim matrices if rows were shortened.
        del self.cell_confidences[n_rows:]
        for matrix in (
            self.cell_ocr_texts,
            self.cell_engine_texts,
            self.cell_grammar_texts,
            self.cell_reviewed,
            self.cell_edited,
        ):
            del matrix[n_rows:]
            for r in range(n_rows):
                del matrix[r][len(self.rows[r]) :]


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
    """OCR every cell of a bordered table separately."""
    if grid.n_rows * grid.n_cols > MAX_GRID_CELLS:
        raise ValueError("Table has too many cells for OCR.")
    height, width = img_rgb.shape[:2]
    inset = 4
    rows: list[list[str]] = []
    confidences: list[list[float | None]] = []
    ocr_texts: list[list[str]] = []
    engine_texts: list[list[str]] = []
    grammar_texts: list[list[str | None]] = []
    reviewed: list[list[bool]] = []
    edited: list[list[bool]] = []
    all_lines: list[OCRLine] = []
    for r in range(grid.n_rows):
        row_values: list[str] = []
        row_conf: list[float | None] = []
        row_ocr: list[str] = []
        row_engine: list[str] = []
        row_grammar: list[str | None] = []
        row_reviewed: list[bool] = []
        row_edited: list[bool] = []
        for c in range(grid.n_cols):
            x0 = max(0, int(grid.xs[c] + inset))
            x1 = min(width, int(grid.xs[c + 1] - inset))
            y0 = max(0, int(grid.ys[r] + inset))
            y1 = min(height, int(grid.ys[r + 1] - inset))
            if x1 - x0 < 4 or y1 - y0 < 4:
                row_values.append("")
                row_conf.append(None)
                row_ocr.append("")
                row_engine.append("")
                row_grammar.append(None)
                row_reviewed.append(False)
                row_edited.append(False)
                continue
            crop = img_rgb[y0:y1, x0:x1]
            gray = cv2.cvtColor(crop, cv2.COLOR_RGB2GRAY)
            if float(gray.mean()) > 248.0 and float(gray.std()) < 4.0:
                row_values.append("")
                row_conf.append(None)
                row_ocr.append("")
                row_engine.append("")
                row_grammar.append(None)
                row_reviewed.append(False)
                row_edited.append(False)
                continue
            prepared = enhance_cell(crop)
            cell_lines = ocr_manager.recognize(prepared)
            all_lines.extend(cell_lines)
            text, raw, conf = _cell_from_lines(cell_lines)
            row_values.append(text)
            row_conf.append(conf)
            row_ocr.append(text)
            row_engine.append(raw)
            row_grammar.append(None)
            row_reviewed.append(False)
            row_edited.append(False)
        rows.append(row_values)
        confidences.append(row_conf)
        ocr_texts.append(row_ocr)
        engine_texts.append(row_engine)
        grammar_texts.append(row_grammar)
        reviewed.append(row_reviewed)
        edited.append(row_edited)
    while rows and all(not cell.strip() for cell in rows[-1]):
        rows.pop()
        confidences.pop()
        ocr_texts.pop()
        engine_texts.pop()
        grammar_texts.pop()
        reviewed.pop()
        edited.pop()
    if not rows:
        rows = []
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
        for col_lines in cells:
            text, raw, conf = _cell_from_lines(col_lines)
            row_values.append(text)
            row_conf.append(conf)
            row_ocr.append(text)
            row_engine.append(raw)
            row_grammar.append(None)
            row_reviewed.append(False)
            row_edited.append(False)
        if any(value.strip() for value in row_values):
            matrix.append(row_values)
            conf_matrix.append(row_conf)
            ocr_matrix.append(row_ocr)
            engine_matrix.append(row_engine)
            grammar_matrix.append(row_grammar)
            reviewed_matrix.append(row_reviewed)
            edited_matrix.append(row_edited)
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
        for mat in (conf_matrix, ocr_matrix, engine_matrix, grammar_matrix, reviewed_matrix, edited_matrix):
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
    )
