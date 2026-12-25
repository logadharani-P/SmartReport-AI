"""Helpers for typing extracted text values into real spreadsheet cells."""
from __future__ import annotations

import math
import re

_INT_RE = re.compile(r"^[+-]?(0|[1-9]\d{0,14})$")
_DEC_RE = re.compile(r"^[+-]?(0|[1-9]\d{0,14})(\.\d+)?$")
_SCI_RE = re.compile(r"^[+-]?(0|[1-9]\d*)(\.\d+)?[eE][+-]?\d{1,3}$")
# Numbers with thousands separators, e.g. 1,234.50 (only if groups are valid)
_GROUPED_RE = re.compile(r"^[+-]?\d{1,3}(,\d{3})+(\.\d+)?$")


def parse_cell_scalar(text: str | None) -> object:
    """Convert OCR / PDF table text to a number when unambiguous; otherwise keep text.

    Leading-zero identifiers (e.g. "00123"), phone numbers, percentages and
    currency strings are intentionally kept as text to avoid corrupting data.
    Strings beginning with '=' are never emitted as formulas by the writers.
    """
    if text is None:
        return None
    raw = str(text).strip()
    if raw == "":
        return None
    candidate = raw
    grouped = False
    if _GROUPED_RE.match(raw):
        candidate = raw.replace(",", "")
        grouped = True
    if _INT_RE.match(candidate) and not grouped:
        try:
            return int(candidate)
        except ValueError:
            return raw
    if _SCI_RE.match(candidate):
        try:
            value = float(candidate)
            if math.isfinite(value):
                return value
        except ValueError:
            return raw
    if _DEC_RE.match(candidate):
        # Keep values like "1.20" as float 1.2; Excel shows the numeric value.
        try:
            value = float(candidate)
            if math.isfinite(value):
                return value
        except ValueError:
            return raw
    if grouped and _DEC_RE.match(candidate):
        try:
            value = float(candidate)
            if math.isfinite(value):
                return value
        except ValueError:
            return raw
    return raw
