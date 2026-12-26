"""OCR engine adapter.

Prefers PaddleOCR (as required by the product specification) and transparently
falls back to RapidOCR (the same PP-OCR family of models running on ONNX
Runtime) when PaddleOCR is not installed or fails to initialise in this
environment. Both engines perform real text recognition on the supplied pixels.
"""
from __future__ import annotations

import importlib.util
import logging
import threading
from dataclasses import dataclass
from typing import Any

import numpy as np

from app.converters.common import ConversionError

logger = logging.getLogger("smartreport.ocr")


class OCRError(ConversionError):
    """OCR could not be performed."""


@dataclass
class OCRLine:
    text: str
    confidence: float
    box: tuple[float, float, float, float]  # x0, y0, x1, y1
    # Original engine text before deterministic pixel-gap space restoration.
    raw_text: str | None = None

    @property
    def spacing_restored(self) -> bool:
        return self.raw_text is not None and self.raw_text != self.text

    @property
    def cx(self) -> float:
        return (self.box[0] + self.box[2]) / 2.0

    @property
    def cy(self) -> float:
        return (self.box[1] + self.box[3]) / 2.0

    @property
    def height(self) -> float:
        return max(1.0, self.box[3] - self.box[1])

    @property
    def width(self) -> float:
        return max(1.0, self.box[2] - self.box[0])


def _poly_to_box(poly: Any) -> tuple[float, float, float, float]:
    if poly is None:
        return (0.0, 0.0, 0.0, 0.0)
    try:
        arr = np.asarray(poly, dtype=float)
        if arr.ndim == 1 and arr.size == 4:
            x0, y0, x1, y1 = arr.tolist()
            return (float(min(x0, x1)), float(min(y0, y1)), float(max(x0, x1)), float(max(y0, y1)))
        if arr.ndim == 2 and arr.shape[1] >= 2:
            xs = arr[:, 0]
            ys = arr[:, 1]
            return (float(xs.min()), float(ys.min()), float(xs.max()), float(ys.max()))
    except Exception:
        pass
    return (0.0, 0.0, 0.0, 0.0)


def _restore_spaces_from_pixels(
    image_rgb: np.ndarray,
    poly: Any,
    text: str,
    chars: Any,
    char_boxes: Any,
) -> str:
    """Restore dropped spaces using pixel whitespace between glyphs.

    RapidOCR's recogniser can join words on small/compressed text. Its
    per-character boxes are sometimes noisy, so a space is inserted only when
    the source pixels show a blank vertical run that (a) spans a plausible
    word-space width relative to the line height and (b) sits between two
    character boxes. If the line already contains spaces, or the character
    boxes do not align with the recognised string, it is left untouched.
    """
    import cv2

    if not text or len(text) < 6:
        return text
    # Never insert spaces into date/number/code tokens. Spacing restoration is
    # only for joined natural-language lines (or mixed prose with numbers).
    if not any(ch.isalpha() for ch in text):
        return text
    if sum(1 for ch in text if ch.isalpha()) < 2:
        return text
    if any(ch.isdigit() for ch in text) and not any(ch.islower() for ch in text):
        return text
    try:
        char_list = list(chars)
        box_list = list(char_boxes)
    except TypeError:
        return text
    if len(char_list) != len(text) or len(box_list) != len(text):
        return text
    if "".join(str(c) for c in char_list) != text:
        return text
    if image_rgb is None or getattr(image_rgb, "size", 0) == 0:
        return text

    box = _poly_to_box(poly)
    h_img, w_img = image_rgb.shape[:2]
    x0 = max(0, int(np.floor(box[0])))
    y0 = max(0, int(np.floor(box[1])))
    x1 = min(w_img, int(np.ceil(box[2])))
    y1 = min(h_img, int(np.ceil(box[3])))
    crop_w = x1 - x0
    crop_h = y1 - y0
    if crop_w < 30 or crop_h < 10:
        return text

    if image_rgb.ndim == 2:
        gray = image_rgb
    elif image_rgb.shape[2] == 4:
        gray = cv2.cvtColor(image_rgb, cv2.COLOR_RGBA2GRAY)
    else:
        gray = cv2.cvtColor(image_rgb, cv2.COLOR_RGB2GRAY)
    crop = gray[y0:y1, x0:x1]
    try:
        _, binary = cv2.threshold(crop, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    except cv2.error:
        return text
    ink_per_col = (binary > 0).sum(axis=0)
    # Ignore light scanner/JPEG speckle when locating true blank columns.
    min_ink = max(1, int(round(crop_h * 0.02)))
    has_ink = ink_per_col > min_ink

    # Character boxes in crop-relative coordinates.
    char_bounds: list[tuple[float, float] | None] = []
    for cb in box_list:
        b = _poly_to_box(cb)
        char_bounds.append((b[0] - x0, b[2] - x0))

    runs: list[tuple[int, int]] = []
    start: int | None = None
    for col, ink in enumerate(has_ink):
        if not ink and start is None:
            start = col
        elif ink and start is not None:
            runs.append((start, col - start))
            start = None
    if start is not None:
        runs.append((start, len(has_ink) - start))
    if not runs:
        return text

    edge_margin = max(2.0, crop_w * 0.02)
    min_space = max(4.0, 0.28 * crop_h)
    inserts: set[int] = set()
    for run_start, run_width in runs:
        if run_width < min_space:
            continue
        if run_start <= edge_margin or (run_start + run_width) >= crop_w - edge_margin:
            continue
        run_center = run_start + run_width / 2.0
        # First character that begins to the right of the blank run's start.
        idx = next(
            (i for i, bounds in enumerate(char_bounds) if bounds is not None and bounds[0] >= run_start + run_width * 0.35),
            None,
        )
        if idx is None or idx <= 0 or idx >= len(text):
            continue
        # Respect spaces the recogniser already produced; only fill missing
        # gaps between directly adjacent glyphs.
        if text[idx - 1].isspace() or text[idx].isspace():
            continue
        prev_bounds = char_bounds[idx - 1]
        next_bounds = char_bounds[idx]
        if prev_bounds is None or next_bounds is None:
            continue
        # The run center must fall in (or very near) the gap between the two
        # glyph boxes; this rejects blank columns inside a single glyph (e.g. "1").
        slack = max(1.5, run_width * 0.2)
        if not (prev_bounds[1] - slack <= run_center <= next_bounds[0] + slack):
            continue
        # Do not split numeric/date/code tokens apart (e.g. "11", "2023-11").
        prev_ch = text[idx - 1]
        next_ch = text[idx]
        if prev_ch.isdigit() and next_ch.isdigit():
            continue
        if prev_ch in "-/.:" and next_ch.isdigit():
            continue
        if next_ch in "-/.:" and prev_ch.isdigit():
            continue
        inserts.add(idx)

    if not inserts:
        return text
    parts: list[str] = []
    for i, ch in enumerate(text):
        if i in inserts and parts:
            parts.append(" ")
        parts.append(ch)
    candidate = "".join(parts)
    if candidate.replace(" ", "") != text.replace(" ", ""):
        return text
    return candidate


class _PaddleBackend:
    name = "paddleocr"

    def __init__(self) -> None:
        from paddleocr import PaddleOCR  # type: ignore

        self._new_api = False
        try:
            self._engine = PaddleOCR(
                use_doc_orientation_classify=False,
                use_doc_unwarping=False,
                use_textline_orientation=False,
                lang="en",
            )
            self._new_api = True
        except TypeError:
            # PaddleOCR 2.x API
            self._engine = PaddleOCR(use_angle_cls=True, lang="en", show_log=False)
            self._new_api = False

    def recognize(self, image_rgb: np.ndarray) -> list[OCRLine]:
        if self._new_api:
            raw = self._engine.predict(image_rgb)
            return self._parse_new(raw)
        raw = self._engine.ocr(image_rgb, cls=True)
        lines: list[OCRLine] = []
        for page in raw or []:
            for entry in page or []:
                try:
                    poly = entry[0]
                    text = entry[1][0]
                    score = float(entry[1][1])
                except Exception:
                    continue
                if text and str(text).strip():
                    lines.append(OCRLine(str(text).strip(), score, _poly_to_box(poly)))
        return lines

    @staticmethod
    def _parse_new(raw: Any) -> list[OCRLine]:
        lines: list[OCRLine] = []
        for page_result in raw or []:
            data: Any = None
            if isinstance(page_result, dict):
                data = page_result.get("res", page_result)
            else:
                candidate = getattr(page_result, "json", None)
                if callable(candidate):
                    try:
                        candidate = candidate()
                    except Exception:
                        candidate = None
                if isinstance(candidate, dict):
                    data = candidate.get("res", candidate)
            if not isinstance(data, dict):
                continue
            texts = data.get("rec_texts") or data.get("texts") or []
            scores = data.get("rec_scores") or data.get("scores") or []
            polys = data.get("rec_polys") or data.get("dt_polys") or data.get("rec_boxes") or []
            for idx, text in enumerate(texts):
                value = str(text or "").strip()
                if not value:
                    continue
                score = float(scores[idx]) if idx < len(scores) else 0.0
                poly = polys[idx] if idx < len(polys) else None
                lines.append(OCRLine(value, score, _poly_to_box(poly)))
        return lines


class _RapidBackend:
    name = "rapidocr"

    def __init__(self) -> None:
        from rapidocr_onnxruntime import RapidOCR  # type: ignore

        self._engine = RapidOCR()

    def recognize(self, image_rgb: np.ndarray) -> list[OCRLine]:
        result = self._engine(image_rgb, return_word_box=True)
        raw = result[0] if isinstance(result, tuple) else result
        lines: list[OCRLine] = []
        for entry in raw or []:
            try:
                poly = entry[0]
                raw_text = str(entry[1]).strip()
                score = float(entry[2])
            except Exception:
                continue
            if not raw_text:
                continue
            text = raw_text
            # RapidOCR occasionally drops spaces on tight/low-resolution
            # lines. Restore them only from clear pixel whitespace between
            # recognised glyph boxes (never by guessing missing words).
            try:
                if len(entry) >= 5:
                    text = _restore_spaces_from_pixels(
                        image_rgb, poly, raw_text, entry[4], entry[3]
                    )
            except Exception:
                text = raw_text
            lines.append(OCRLine(text, score, _poly_to_box(poly), raw_text=raw_text))
        return lines


class OCREngineManager:
    def __init__(self) -> None:
        self._backend: Any = None
        self._lock = threading.Lock()

    @property
    def engine_name(self) -> str:
        return getattr(self._backend, "name", "uninitialised")

    def _candidate_order(self) -> list[str]:
        from app.core.config import settings

        choice = (settings.ocr_engine or "auto").lower()
        has_paddle = importlib.util.find_spec("paddleocr") is not None
        has_rapid = importlib.util.find_spec("rapidocr_onnxruntime") is not None
        if choice == "paddle":
            return ["paddle"] if has_paddle else []
        if choice == "rapid":
            return ["rapid"] if has_rapid else []
        order: list[str] = []
        if has_paddle:
            order.append("paddle")
        if has_rapid:
            order.append("rapid")
        return order

    def _ensure_backend(self, exclude: set[str] | None = None) -> None:
        if self._backend is not None and not (exclude and self._backend.name in exclude):
            return
        with self._lock:
            if self._backend is not None and not (exclude and self._backend.name in exclude):
                return
            errors: list[str] = []
            for name in self._candidate_order():
                if exclude and name in exclude:
                    continue
                try:
                    if name == "paddle":
                        backend = _PaddleBackend()
                    else:
                        backend = _RapidBackend()
                    self._backend = backend
                    logger.info("OCR backend initialised: %s", backend.name)
                    return
                except Exception as exc:  # pragma: no cover - environment specific
                    logger.warning("OCR backend %s failed to initialise: %s", name, exc)
                    errors.append(f"{name}: {exc}")
            if not self._candidate_order():
                raise OCRError(
                    "No OCR engine is installed on the server. Install PaddleOCR (paddlepaddle + paddleocr) "
                    "or RapidOCR (rapidocr-onnxruntime) to enable image text extraction."
                )
            raise OCRError(
                "The installed OCR engine could not be initialised on this server. "
                "Check the server logs for the OCR initialisation error."
            )

    def recognize(self, image_rgb: np.ndarray) -> list[OCRLine]:
        """Recognise text in an RGB numpy image. Falls back to the next backend if
        the preferred backend raises at runtime."""
        tried: set[str] = set()
        last_exc: Exception | None = None
        for _ in range(2):
            try:
                self._ensure_backend(exclude=tried)
            except OCRError:
                raise
            backend = self._backend
            tried.add(backend.name)
            try:
                return backend.recognize(image_rgb)
            except Exception as exc:  # runtime failure -> try fallback once
                logger.warning("OCR backend %s failed during recognition: %s", backend.name, exc)
                last_exc = exc
                with self._lock:
                    if self._backend is backend:
                        self._backend = None
                continue
        raise OCRError(
            "Text recognition failed while processing this image. The OCR engine reported an internal error."
        ) from last_exc


ocr_manager = OCREngineManager()


def confidence_stats(lines: list[OCRLine]) -> tuple[float, float]:
    """Return (char-weighted mean confidence, fraction of characters below threshold)."""
    from app.core.config import settings

    total = 0
    weighted = 0.0
    low = 0
    for line in lines:
        n = max(1, len(line.text))
        total += n
        confidence = max(0.0, min(1.0, float(line.confidence)))
        weighted += confidence * n
        if confidence < settings.ocr_min_confidence:
            low += n
    if total == 0:
        return 0.0, 1.0
    return weighted / total, low / total


def confidence_warning(lines: list[OCRLine], ctx: Any) -> None:
    """Add an honest low-confidence warning to the conversion context when needed."""
    from app.core.config import settings

    if not lines:
        return
    avg, low_ratio = confidence_stats(lines)
    if avg < settings.ocr_min_avg_confidence or low_ratio > 0.25:
        ctx.warn(
            f"OCR confidence was low (average {avg * 100:.0f}%; {low_ratio * 100:.0f}% of recognised text fell below "
            f"{settings.ocr_min_confidence * 100:.0f}% confidence). Some content may be inaccurate and may require "
            "manual review."
        )
