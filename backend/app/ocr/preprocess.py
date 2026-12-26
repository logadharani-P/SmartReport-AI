"""OCR preprocessing with OpenCV: loading, orientation, deskewing, de-noising,
contrast enhancement, adaptive thresholding and per-image strategy selection.

The original image is always preserved alongside the prepared image, and all
coordinate transforms are recorded so OCR boxes (prepared-image coordinates)
can be mapped back to the original page for review/overlay.
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from PIL import Image, ImageOps

from app.converters.common import ConversionError

logger = logging.getLogger("smartreport.ocr")

# Maximum side used for the quick OCR probes that choose orientation/strategy.
_PROBE_MAX_SIDE = 512

# Page-boundary/perspective detection is deliberately conservative: it only
# rewrites the image when a clearly visible page sits on a darker background
# with a non-rectangular quadrilateral boundary. Full-frame scans are skipped.
_PAGE_DETECT_MAX_SIDE = 1000


def load_image_rgb(path: Path) -> np.ndarray:
    try:
        with Image.open(path) as img:
            img.seek(0)
            transposed = ImageOps.exif_transpose(img)
            return np.asarray(transposed.convert("RGB"), dtype=np.uint8).copy()
    except Exception as exc:
        raise ConversionError("The image could not be read for OCR. It may be corrupt.") from exc


def _as_rgb(img: np.ndarray) -> np.ndarray:
    if img is None:
        raise ConversionError("The image could not be read for OCR. It may be corrupt.")
    if img.ndim == 2:
        return cv2.cvtColor(img, cv2.COLOR_GRAY2RGB)
    if img.shape[2] == 4:
        return cv2.cvtColor(img, cv2.COLOR_RGBA2RGB)
    return img


def _to_gray(img_rgb: np.ndarray) -> np.ndarray:
    if img_rgb.ndim == 2:
        return img_rgb
    return cv2.cvtColor(img_rgb, cv2.COLOR_RGB2GRAY)


def _as_homography(matrix: Any) -> np.ndarray | None:
    if matrix is None:
        return None
    arr = np.asarray(matrix, dtype=np.float64)
    if arr.shape == (2, 3):
        arr = np.vstack([arr, [0.0, 0.0, 1.0]])
    return arr


def _order_quad(points: np.ndarray) -> np.ndarray:
    """Order four corners as top-left, top-right, bottom-right, bottom-left."""
    pts = np.asarray(points, dtype=np.float32).reshape(4, 2)
    sums = pts.sum(axis=1)
    diffs = np.diff(pts, axis=1).reshape(-1)
    ordered = np.zeros((4, 2), dtype=np.float32)
    ordered[0] = pts[int(np.argmin(sums))]
    ordered[2] = pts[int(np.argmax(sums))]
    ordered[1] = pts[int(np.argmin(diffs))]
    ordered[3] = pts[int(np.argmax(diffs))]
    return ordered


def _detect_page_quad(img_rgb: np.ndarray) -> tuple[np.ndarray | None, dict[str, Any]]:
    """Detect a visible light page quadrilateral on a darker border/background.

    Returns ``(quad, info)`` where quad is ordered TL, TR, BR, BL in original
    image coordinates, or ``None`` when no reliable page boundary is visible.
    """
    gray = _to_gray(img_rgb)
    h, w = gray.shape[:2]
    info: dict[str, Any] = {"detected": False, "corrected": False, "reason": "not_evaluated"}
    if min(h, w) < 200:
        info["reason"] = "image_too_small"
        return None, info
    scale = min(1.0, _PAGE_DETECT_MAX_SIDE / float(max(h, w)))
    sw, sh = max(1, int(round(w * scale))), max(1, int(round(h * scale)))
    small = cv2.resize(gray, (sw, sh), interpolation=cv2.INTER_AREA) if scale < 1.0 else gray

    # A page photograph needs a visible darker background around the page.
    border = np.concatenate(
        [small[: max(2, sh // 50), :].ravel(), small[-max(2, sh // 50) :, :].ravel(),
         small[:, : max(2, sw // 50)].ravel(), small[:, -max(2, sw // 50) :].ravel()]
    )
    border_mean = float(border.mean()) if border.size else 0.0
    center = small[sh // 4 : (3 * sh) // 4, sw // 4 : (3 * sw) // 4]
    center_median = float(np.median(center)) if center.size else border_mean
    if center_median < 170.0 or border_mean > center_median - 20.0:
        info["reason"] = "no_separating_background"
        info["border_mean"] = round(border_mean, 1)
        info["page_median"] = round(center_median, 1)
        return None, info

    blur = cv2.GaussianBlur(small, (5, 5), 0)
    try:
        _thr, binary = cv2.threshold(blur, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    except cv2.error:
        info["reason"] = "threshold_failed"
        return None, info
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (7, 7))
    closed = cv2.morphologyEx(binary, cv2.MORPH_CLOSE, kernel, iterations=2)
    contours, _hierarchy = cv2.findContours(closed, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not contours:
        info["reason"] = "no_contour"
        return None, info
    contour = max(contours, key=cv2.contourArea)
    area = float(cv2.contourArea(contour))
    area_ratio = area / float(sw * sh)
    info["area_ratio"] = round(area_ratio, 3)
    if area_ratio < 0.15 or area_ratio > 0.93:
        info["reason"] = "page_fills_frame_or_too_small"
        return None, info
    x, y, cw, ch = cv2.boundingRect(contour)
    if x <= 1 and y <= 1 and x + cw >= sw - 1 and y + ch >= sh - 1:
        info["reason"] = "page_fills_frame"
        return None, info

    perimeter = cv2.arcLength(contour, True)
    approx = None
    for epsilon in (0.015, 0.02, 0.03, 0.045):
        candidate = cv2.approxPolyDP(contour, epsilon * perimeter, True)
        if len(candidate) == 4 and cv2.isContourConvex(candidate):
            approx = candidate
            break
    if approx is None:
        info["reason"] = "not_quadrilateral"
        return None, info

    quad = _order_quad(approx.reshape(4, 2) / max(scale, 1e-6))
    tl, tr, br, bl = quad
    top_w = float(np.linalg.norm(tr - tl))
    bottom_w = float(np.linalg.norm(br - bl))
    left_h = float(np.linalg.norm(bl - tl))
    right_h = float(np.linalg.norm(br - tr))
    if min(top_w, bottom_w, left_h, right_h) < 150.0:
        info["reason"] = "page_too_small"
        return None, info
    aspect = max(top_w, bottom_w) / max(1.0, max(left_h, right_h))
    if aspect < 0.25 or aspect > 4.0:
        info["reason"] = "implausible_aspect"
        return None, info
    # Only resample when the boundary actually shows perspective/tilt.
    deviation = max(
        abs(float(tl[1] - tr[1])),
        abs(float(bl[1] - br[1])),
        abs(float(tl[0] - bl[0])),
        abs(float(tr[0] - br[0])),
    ) / max(top_w, bottom_w, left_h, right_h)
    info["corner_deviation"] = round(float(deviation), 4)
    if deviation < 0.008:
        info["reason"] = "already_rectangular"
        return None, info
    info["detected"] = True
    info["reason"] = "ok"
    return quad, info


def _correct_perspective(
    img_rgb: np.ndarray, quad: np.ndarray
) -> tuple[np.ndarray, np.ndarray]:
    """Warp a detected page quad to a fronto-parallel rectangle.

    Returns ``(rectified_rgb, homography)`` where homography is a 3x3 matrix
    mapping original pixel coordinates into rectified page coordinates.
    """
    tl, tr, br, bl = [np.asarray(p, dtype=np.float32) for p in quad]
    width = max(float(np.linalg.norm(tr - tl)), float(np.linalg.norm(br - bl)))
    height = max(float(np.linalg.norm(bl - tl)), float(np.linalg.norm(br - tr)))
    out_w, out_h = int(round(width)), int(round(height))
    max_side = 3200
    if max(out_w, out_h) > max_side:
        s = max_side / float(max(out_w, out_h))
        out_w, out_h = max(1, int(round(out_w * s))), max(1, int(round(out_h * s)))
    dst = np.array(
        [[0.0, 0.0], [out_w - 1.0, 0.0], [out_w - 1.0, out_h - 1.0], [0.0, out_h - 1.0]],
        dtype=np.float32,
    )
    src = np.array([tl, tr, br, bl], dtype=np.float32)
    homography = cv2.getPerspectiveTransform(src, dst)
    rectified = cv2.warpPerspective(
        img_rgb,
        homography,
        (out_w, out_h),
        flags=cv2.INTER_CUBIC,
        borderMode=cv2.BORDER_CONSTANT,
        borderValue=(255, 255, 255),
    )
    return rectified, homography


def _estimate_skew_angle(gray: np.ndarray) -> float:
    """Estimate small skew angles with a horizontal projection-profile search."""
    h, w = gray.shape[:2]
    if min(h, w) < 40:
        return 0.0
    scale = min(1.0, 900.0 / max(h, w))
    small = cv2.resize(
        gray, (max(1, int(w * scale)), max(1, int(h * scale))), interpolation=cv2.INTER_AREA
    )
    try:
        _, binary = cv2.threshold(small, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    except cv2.error:
        return 0.0
    ink_ratio = float((binary > 0).mean())
    if ink_ratio < 0.002 or ink_ratio > 0.6:
        return 0.0
    sh, sw = binary.shape[:2]
    center = (sw / 2.0, sh / 2.0)

    def projection_variance(angle: float) -> float:
        if abs(angle) < 1e-6:
            rotated = binary
        else:
            matrix = cv2.getRotationMatrix2D(center, float(angle), 1.0)
            rotated = cv2.warpAffine(
                binary,
                matrix,
                (sw, sh),
                flags=cv2.INTER_NEAREST,
                borderMode=cv2.BORDER_CONSTANT,
                borderValue=0,
            )
        projection = rotated.sum(axis=1, dtype=np.float64) / 255.0
        return float(projection.var())

    base_score = projection_variance(0.0)
    best_angle = 0.0
    best_score = -1.0
    # Search a slightly wider range than typical scanner skew; coarse then fine.
    for angle in np.arange(-10.0, 10.01, 0.5):
        score = projection_variance(float(angle))
        if score > best_score:
            best_score = score
            best_angle = float(angle)
    if abs(best_angle) < 0.75:
        return 0.0
    # Refine around the best coarse angle.
    for angle in np.arange(best_angle - 0.4, best_angle + 0.41, 0.2):
        if abs(angle) > 12.0:
            continue
        score = projection_variance(float(angle))
        if score > best_score:
            best_score = score
            best_angle = float(angle)
    # Only act on a clear skew to avoid harming clean or handwriting-style
    # images; moderate skews below ~1 degree are handled by the OCR engine.
    if abs(best_angle) < 0.9 or best_score < base_score * 1.15:
        return 0.0
    return round(float(best_angle), 2)


def enhance_for_ocr(img_rgb: np.ndarray) -> np.ndarray:
    """Legacy fixed pipeline retained for callers that expect a plain image.

    New OCR conversions use :func:`prepare_image_for_ocr`, which selects the
    best strategy per image and preserves the original + transform metadata.
    """
    img_rgb = _as_rgb(img_rgb)
    h, w = img_rgb.shape[:2]
    if h < 10 or w < 10:
        raise ConversionError("The image is too small to contain readable text.")
    # 1. Upscale small screenshots / low-resolution images.
    gray = _to_gray(img_rgb)
    if w < 1300:
        factor = min(2.0, 1400.0 / max(1, w))
        gray = cv2.resize(gray, (int(w * factor), int(h * factor)), interpolation=cv2.INTER_CUBIC)
    # 2. Edge-preserving denoise.
    try:
        gray = cv2.fastNlMeansDenoising(gray, None, h=6, templateWindowSize=7, searchWindowSize=15)
    except cv2.error:
        gray = cv2.GaussianBlur(gray, (3, 3), 0)
    # 3. Local contrast enhancement.
    clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
    gray = clahe.apply(gray)
    # 4. Deskew (orientation correction).
    angle = _estimate_skew_angle(gray)
    if abs(angle) >= 0.75:
        gh, gw = gray.shape[:2]
        matrix = cv2.getRotationMatrix2D((gw / 2.0, gh / 2.0), angle, 1.0)
        gray = cv2.warpAffine(
            gray, matrix, (gw, gh), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_CONSTANT, borderValue=255
        )
        logger.info("Deskewed image by %.1f degrees", angle)
    # 5. Mild sharpening for text edges.
    blurred = cv2.GaussianBlur(gray, (0, 0), 1.1)
    sharpened = cv2.addWeighted(gray, 1.35, blurred, -0.35, 0)
    return cv2.cvtColor(sharpened, cv2.COLOR_GRAY2RGB)


def enhance_cell(crop_rgb: np.ndarray) -> np.ndarray:
    """Prepare a single table cell crop for OCR: upscale small cells, add padding,
    enhance local contrast."""
    if crop_rgb is None or crop_rgb.size == 0:
        return np.full((40, 120, 3), 255, dtype=np.uint8)
    if crop_rgb.ndim == 2:
        crop_rgb = cv2.cvtColor(crop_rgb, cv2.COLOR_GRAY2RGB)
    h, w = crop_rgb.shape[:2]
    gray = cv2.cvtColor(crop_rgb, cv2.COLOR_RGB2GRAY)
    target_h = 52
    if h < target_h:
        factor = min(4.0, target_h / max(1, h))
        gray = cv2.resize(gray, (int(w * factor), int(h * factor)), interpolation=cv2.INTER_CUBIC)
    if gray.shape[1] < 120:
        factor = min(3.0, 180.0 / max(1, gray.shape[1]))
        gray = cv2.resize(gray, (int(gray.shape[1] * factor), int(gray.shape[0] * factor)), interpolation=cv2.INTER_CUBIC)
    clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(4, 4))
    gray = clahe.apply(gray)
    padded = cv2.copyMakeBorder(gray, 10, 10, 12, 12, cv2.BORDER_CONSTANT, value=255)
    return cv2.cvtColor(padded, cv2.COLOR_GRAY2RGB)


# --------------------------------------------------------------------------- adaptive pipeline


@dataclass
class PreparedImage:
    """Prepared OCR image + original image + coordinate transform metadata."""

    image_rgb: np.ndarray
    original_rgb: np.ndarray
    strategy: str
    diagnostics: dict[str, Any] = field(default_factory=dict)
    orientation_angle: int = 0
    skew_angle: float = 0.0
    upscale_factor: float = 1.0
    forward_matrix: np.ndarray | None = None  # original px -> prepared px (2x3)
    inverse_matrix: np.ndarray | None = None  # prepared px -> original px (2x3)

    @property
    def original_size(self) -> tuple[int, int]:
        h, w = self.original_rgb.shape[:2]
        return int(w), int(h)

    @property
    def prepared_size(self) -> tuple[int, int]:
        h, w = self.image_rgb.shape[:2]
        return int(w), int(h)

    def map_point_to_original(self, x: float, y: float) -> tuple[float, float]:
        if self.inverse_matrix is None:
            return float(x), float(y)
        homography = _as_homography(self.inverse_matrix)
        if homography is None:
            return float(x), float(y)
        ox = float(homography[0, 0] * x + homography[0, 1] * y + homography[0, 2])
        oy = float(homography[1, 0] * x + homography[1, 1] * y + homography[1, 2])
        denom = float(homography[2, 0] * x + homography[2, 1] * y + homography[2, 2])
        if abs(denom) < 1e-9:
            return float(x), float(y)
        return ox / denom, oy / denom

    def map_box_to_original(self, box: tuple[float, float, float, float]) -> tuple[float, float, float, float]:
        x0, y0, x1, y1 = box
        if self.inverse_matrix is None:
            return (float(x0), float(y0), float(x1), float(y1))
        corners = [
            self.map_point_to_original(x0, y0),
            self.map_point_to_original(x1, y0),
            self.map_point_to_original(x1, y1),
            self.map_point_to_original(x0, y1),
        ]
        xs = [p[0] for p in corners]
        ys = [p[1] for p in corners]
        w, h = self.original_size
        return (
            round(max(0.0, min(float(w), min(xs))), 1),
            round(max(0.0, min(float(h), min(ys))), 1),
            round(max(0.0, min(float(w), max(xs))), 1),
            round(max(0.0, min(float(h), max(ys))), 1),
        )

    def to_original_lines(self, lines: list[Any]) -> list[Any]:
        """Return new OCRLine objects with boxes mapped into original image coordinates."""
        from app.ocr.engine import OCRLine

        mapped: list[OCRLine] = []
        for line in lines:
            mapped.append(
                OCRLine(
                    text=line.text,
                    confidence=float(line.confidence),
                    box=self.map_box_to_original(line.box),
                    raw_text=getattr(line, "raw_text", None),
                )
            )
        return mapped

    def metadata(self, timings: dict[str, float] | None = None) -> dict[str, Any]:
        info = dict(self.diagnostics)
        if timings:
            info["timings_seconds"] = {k: round(float(v), 3) for k, v in timings.items()}
        return info


def _rotate_orientation(img_rgb: np.ndarray, angle: int) -> np.ndarray:
    if angle == 90:
        return cv2.rotate(img_rgb, cv2.ROTATE_90_CLOCKWISE)
    if angle == 180:
        return cv2.rotate(img_rgb, cv2.ROTATE_180)
    if angle == 270:
        return cv2.rotate(img_rgb, cv2.ROTATE_90_COUNTERCLOCKWISE)
    return img_rgb


def _orientation_matrix(angle: int, w: int, h: int) -> np.ndarray:
    """3x3 matrix mapping original coordinates to orientation-rotated coordinates."""
    if angle == 90:  # clockwise: new dims (h, w); (x, y) -> (h - y, x)
        return np.array([[0.0, -1.0, float(h)], [1.0, 0.0, 0.0], [0.0, 0.0, 1.0]])
    if angle == 180:
        return np.array([[-1.0, 0.0, float(w)], [0.0, -1.0, float(h)], [0.0, 0.0, 1.0]])
    if angle == 270:  # counter-clockwise: new dims (h, w); (x, y) -> (y, w - x)
        return np.array([[0.0, 1.0, 0.0], [-1.0, 0.0, float(w)], [0.0, 0.0, 1.0]])
    return np.eye(3)


def _probe_score(lines: list[Any]) -> dict[str, Any]:
    if not lines:
        return {"confidence": 0.0, "chars": 0, "low_conf_ratio": 1.0, "lines": 0, "value": -1.0}
    total = 0
    weighted = 0.0
    low = 0
    for line in lines:
        n = max(1, len(line.text.strip()))
        conf = max(0.0, min(1.0, float(line.confidence)))
        total += n
        weighted += conf * n
        if conf < 0.75:
            low += n
    conf_avg = weighted / max(1, total)
    low_ratio = low / max(1, total)
    return {
        "confidence": round(conf_avg, 4),
        "chars": int(total),
        "low_conf_ratio": round(low_ratio, 4),
        "lines": len(lines),
        "value": round(conf_avg * 0.7 + min(1.0, total / 160.0) * 0.3 - low_ratio * 0.35, 4),
    }


def _probe_recognize(img_rgb: np.ndarray) -> list[Any]:
    from app.ocr.engine import ocr_manager

    return ocr_manager.recognize(img_rgb)


def _downscale_for_probe(img_rgb: np.ndarray, max_side: int | None = None) -> np.ndarray:
    limit = int(_PROBE_MAX_SIDE if max_side is None else max_side)
    h, w = img_rgb.shape[:2]
    if max(h, w) <= limit:
        return img_rgb
    scale = limit / float(max(h, w))
    return cv2.resize(
        img_rgb, (max(1, int(round(w * scale))), max(1, int(round(h * scale)))), interpolation=cv2.INTER_AREA
    )


def _axis_orientation(gray: np.ndarray) -> tuple[int, int]:
    """Use projection profiles to choose the horizontal reading axis.

    Returns the best of (0, 90) where 0 means rows are text lines and 90 means
    the page is rotated a quarter turn (direction still decided by OCR probe).
    """
    h, w = gray.shape[:2]
    scale = min(1.0, 600.0 / max(h, w))
    small = cv2.resize(gray, (max(1, int(w * scale)), max(1, int(h * scale))), interpolation=cv2.INTER_AREA)
    try:
        _, binary = cv2.threshold(small, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    except cv2.error:
        return 0, 0
    if float((binary > 0).mean()) < 0.002:
        return 0, 0
    row_profile = binary.sum(axis=1, dtype=np.float64)
    col_profile = binary.sum(axis=0, dtype=np.float64)
    row_var = float(row_profile.var())
    col_var = float(col_profile.var())
    axis = 90 if col_var > row_var * 1.05 else 0
    return axis, axis


def _detect_orientation(img_rgb: np.ndarray) -> tuple[int, dict[str, Any]]:
    """Return the clockwise rotation (0/90/180/270) that makes the page upright.

    Coarse axis is chosen from projection variance, then a cheap OCR probe
    compares the two directions along that axis (0 vs 180, 90 vs 270).
    """
    gray = _to_gray(img_rgb)
    axis, _ = _axis_orientation(gray)
    candidates = (0, 180) if axis == 0 else (90, 270)
    probe_base = _downscale_for_probe(img_rgb)
    results: dict[str, dict[str, Any]] = {}
    probe_scores: list[tuple[int, dict[str, Any]]] = []
    for angle in candidates:
        rotated = _rotate_orientation(probe_base, angle)
        try:
            lines = _probe_recognize(rotated)
        except Exception:
            lines = []
        info = _probe_score(lines)
        results[str(angle)] = info
        probe_scores.append((angle, info))
    # Keep the canonical axis orientation unless the alternate direction is
    # clearly better. Angle-classifying OCR engines can read upside-down short
    # text with near-identical confidence, so a near tie must not rotate the
    # page (doing so would reverse table row order and layout coordinates).
    first_angle, first_info = probe_scores[0]
    best_angle = first_angle
    best_value = float(first_info.get("value", -1e9))
    if len(probe_scores) > 1:
        other_angle, other_info = probe_scores[1]
        other_value = float(other_info.get("value", -1e9))
        if other_value - best_value > 0.015:
            best_angle = other_angle
            best_value = other_value
    return best_angle, {"axis": axis, "scores": results, "chosen": best_angle}


def _make_deskewed_gray(gray: np.ndarray, factor: float, skew_angle: float) -> np.ndarray:
    h, w = gray.shape[:2]
    if abs(factor - 1.0) > 1e-3:
        gray = cv2.resize(
            gray,
            (max(1, int(round(w * factor))), max(1, int(round(h * factor)))),
            interpolation=cv2.INTER_CUBIC,
        )
    if abs(skew_angle) >= 0.75:
        gh, gw = gray.shape[:2]
        matrix = cv2.getRotationMatrix2D((gw / 2.0, gh / 2.0), float(skew_angle), 1.0)
        gray = cv2.warpAffine(
            gray, matrix, (gw, gh), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_CONSTANT, borderValue=255
        )
    return gray


def _candidate_clean(gray: np.ndarray) -> np.ndarray:
    blurred = cv2.GaussianBlur(gray, (0, 0), 1.0)
    return cv2.addWeighted(gray, 1.2, blurred, -0.2, 0)


def _candidate_enhanced(gray: np.ndarray) -> np.ndarray:
    try:
        denoised = cv2.fastNlMeansDenoising(gray, None, h=6, templateWindowSize=7, searchWindowSize=15)
    except cv2.error:
        denoised = cv2.GaussianBlur(gray, (3, 3), 0)
    clahe = cv2.createCLAHE(clipLimit=1.8, tileGridSize=(8, 8))
    enhanced = clahe.apply(denoised)
    blurred = cv2.GaussianBlur(enhanced, (0, 0), 1.0)
    return cv2.addWeighted(enhanced, 1.25, blurred, -0.25, 0)


def _candidate_binary(gray: np.ndarray) -> np.ndarray:
    blurred = cv2.GaussianBlur(gray, (3, 3), 0)
    h, w = gray.shape[:2]
    block = max(15, (min(h, w) // 18) | 1)
    binary = cv2.adaptiveThreshold(
        blurred, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY, block, 12
    )
    return cv2.medianBlur(binary, 3)


_CANDIDATES: tuple[tuple[str, Any], ...] = (
    ("clean", _candidate_clean),
    ("enhanced", _candidate_enhanced),
    ("adaptive_binary", _candidate_binary),
)


def prepare_image_for_ocr(img_rgb: np.ndarray) -> PreparedImage:
    """Prepare an image for OCR using per-image strategy selection.

    The original RGB image is preserved unchanged. Orientation is corrected via
    projection profile + OCR probe, skew via projection search, and the final
    illumination/threshold strategy is chosen by an OCR probe over the same
    geometric transform. Confidence scores from probes are used for ranking
    only; they are never edited to inflate reported confidence.
    """
    t_start = time.perf_counter()
    img_rgb = _as_rgb(img_rgb)
    h, w = img_rgb.shape[:2]
    if h < 10 or w < 10:
        raise ConversionError("The image is too small to contain readable text.")
    original_rgb = img_rgb.copy()
    original_h, original_w = original_rgb.shape[:2]
    timings: dict[str, float] = {}

    # Detect a photographed page boundary and correct perspective before any
    # OCR probe. Full-frame scans/images are left untouched (identity transform).
    t0 = time.perf_counter()
    page_quad, page_info = _detect_page_quad(img_rgb)
    perspective_h = np.eye(3, dtype=np.float64)
    rectified_rgb = img_rgb
    if page_quad is not None:
        try:
            rectified_rgb, perspective_h = _correct_perspective(img_rgb, page_quad)
            page_info["corrected"] = True
            page_info["page_size"] = [int(rectified_rgb.shape[1]), int(rectified_rgb.shape[0])]
            page_info["corners"] = [[round(float(px), 1), round(float(py), 1)] for px, py in page_quad]
        except cv2.error:
            logger.warning("Page perspective correction failed; continuing with original geometry")
            rectified_rgb = img_rgb
            perspective_h = np.eye(3, dtype=np.float64)
            page_info["corrected"] = False
            page_info["reason"] = "warp_failed"
    timings["page_detection"] = time.perf_counter() - t0

    t0 = time.perf_counter()
    orientation_angle, orientation_info = _detect_orientation(rectified_rgb)
    timings["orientation_probe"] = time.perf_counter() - t0

    base_rgb = _rotate_orientation(rectified_rgb, orientation_angle)
    base_gray = _to_gray(base_rgb)
    rw, rh = rectified_rgb.shape[1], rectified_rgb.shape[0]

    t0 = time.perf_counter()
    skew_angle = _estimate_skew_angle(base_gray)
    timings["skew_estimate"] = time.perf_counter() - t0

    bh, bw = base_gray.shape[:2]
    if max(bh, bw) > 3200:
        factor = 3200.0 / float(max(bh, bw))
    elif bw < 1000:
        factor = min(2.5, 1600.0 / float(max(1, bw)))
    else:
        factor = 1.0
    factor = max(0.25, float(factor))

    t0 = time.perf_counter()
    deskewed_gray = _make_deskewed_gray(base_gray, factor, skew_angle)
    timings["geometry"] = time.perf_counter() - t0

    # Evaluate each pixel-processing strategy on the identical geometry.
    t0 = time.perf_counter()
    evaluated: list[tuple[str, np.ndarray, dict[str, Any]]] = []
    for name, fn in _CANDIDATES:
        try:
            candidate_full = fn(deskewed_gray)
        except cv2.error:
            continue
        # Probe on the prepared image directly: when it is small (<= probe
        # limit) this is already the exact image that will be recognised.
        probe_img = candidate_full
        if max(probe_img.shape[:2]) > _PROBE_MAX_SIDE:
            probe_img = _downscale_for_probe(candidate_full)
        if probe_img.ndim == 2:
            probe_img = cv2.cvtColor(probe_img, cv2.COLOR_GRAY2RGB)
        try:
            probe_lines = _probe_recognize(probe_img)
        except Exception:
            probe_lines = []
        info = _probe_score(probe_lines)
        info["name"] = name
        evaluated.append((name, candidate_full, info))
    timings["strategy_probes"] = time.perf_counter() - t0

    max_chars = max((info["chars"] for _n, _img, info in evaluated), default=1) or 1
    best_name = ""
    best_rgb: np.ndarray | None = None
    best_score = -1e9
    candidate_diag: list[dict[str, Any]] = []
    for name, candidate_full, info in evaluated:
        # Ranking score: confidence + recognized content relative to the best
        # candidate, with a penalty for low-confidence characters.
        score = (
            0.70 * float(info["confidence"])
            + 0.30 * (float(info["chars"]) / float(max_chars))
            - 0.35 * float(info["low_conf_ratio"])
        )
        info["relative_score"] = round(score, 4)
        candidate_diag.append(
            {
                "name": name,
                "confidence": info["confidence"],
                "chars": info["chars"],
                "lines": info["lines"],
                "low_conf_ratio": info["low_conf_ratio"],
                "score": round(score, 4),
            }
        )
        if score > best_score:
            best_score = score
            best_name = name
            best_rgb = candidate_full

    if best_rgb is None:
        # Defensive fallback: plain deskewed image.
        best_name = "fallback_gray"
        best_rgb = deskewed_gray
    if best_rgb.ndim == 2:
        best_rgb = cv2.cvtColor(best_rgb, cv2.COLOR_GRAY2RGB)

    # Compose the transform original -> prepared. Without perspective
    # correction this is the same affine transform as before; with perspective
    # it is a full projective homography (original px -> prepared px).
    orientation_m = _orientation_matrix(orientation_angle, rw, rh)
    scale_m = np.array(
        [[factor, 0.0, 0.0], [0.0, factor, 0.0], [0.0, 0.0, 1.0]], dtype=np.float64
    )
    ph, pw = deskewed_gray.shape[:2]
    if abs(skew_angle) >= 0.75:
        warp_2x3 = cv2.getRotationMatrix2D((pw / 2.0, ph / 2.0), float(skew_angle), 1.0)
        skew_m = np.vstack([warp_2x3, [0.0, 0.0, 1.0]])
    else:
        skew_m = np.eye(3)
    forward_3x3 = skew_m @ scale_m @ orientation_m @ perspective_h
    has_projective = bool(page_info.get("corrected")) or bool(
        np.any(np.abs(forward_3x3[2, :2]) > 1e-9)
    )
    forward = forward_3x3 if has_projective else forward_3x3[:2, :]
    inverse_3x3 = np.linalg.inv(forward_3x3)
    inverse = inverse_3x3 if has_projective else inverse_3x3[:2, :]
    timings["total_prepare"] = time.perf_counter() - t_start

    diagnostics: dict[str, Any] = {
        "strategy": best_name,
        "orientation_angle": int(orientation_angle),
        "skew_angle": float(skew_angle),
        "upscale_factor": round(factor, 3),
        "input_size": [int(original_w), int(original_h)],
        "prepared_size": [int(best_rgb.shape[1]), int(best_rgb.shape[0])],
        "orientation_probe": orientation_info,
        "perspective": page_info,
        "perspective_corrected": bool(page_info.get("corrected")),
        "candidates": candidate_diag,
        "timings_seconds": {k: round(float(v), 3) for k, v in timings.items()},
    }
    logger.info(
        "OCR preprocessing chose %s (orientation=%s deg, skew=%.2f deg, scale=%.2f, perspective=%s, %.2fs)",
        best_name,
        orientation_angle,
        skew_angle,
        factor,
        bool(page_info.get("corrected")),
        timings["total_prepare"],
    )
    return PreparedImage(
        image_rgb=best_rgb,
        original_rgb=original_rgb,
        strategy=best_name,
        diagnostics=diagnostics,
        orientation_angle=int(orientation_angle),
        skew_angle=float(skew_angle),
        upscale_factor=float(factor),
        forward_matrix=forward,
        inverse_matrix=inverse,
    )
