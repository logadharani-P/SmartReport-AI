"""Shared scoring helpers for OCR sample evaluation and regression tests.

These helpers compare real OCR output against the known text used to render the
deterministic sample images. They do not alter engine confidence scores.
"""
from __future__ import annotations

import re
import unicodedata

from app.ocr.engine import OCRLine, confidence_stats

EXPECTED_TEXT: dict[str, str] = {
    "clear_printed": (
        "Quarterly Operations Report The field team resolved every support ticket on time. "
        "Invoices are processed locally and securely. Total revenue reached 125000 in 2025."
    ),
    "low_resolution": (
        "INVOICE NOTICE Payment is due within 30 days. Account number 0042-7781."
    ),
    "skewed_document": (
        "Customer Service Summary The support desk answered 420 calls this week. "
        "Average response time was 2 minutes. All urgent tickets were closed by Friday."
    ),
    "handwritten_note": (
        "Please review the attached invoice. Payment is due on Friday. "
        "Call me if you have any questions."
    ),
}

EXPECTED_TABLES: dict[str, list[list[str]]] = {
    "bordered_table": [
        ["Employee", "Department", "Start Date", "Salary"],
        ["E1024", "Finance", "2024-03-15", "5200"],
        ["E2057", "Operations", "2023-11-02", "4750"],
        ["E3188", "Engineering", "2025-01-20", "6100"],
    ],
    "borderless_table": [
        ["Product", "Units", "Unit Price", "Revenue"],
        ["Laptop Pro", "12", "1200", "14400"],
        ["Office Chair", "25", "180", "4500"],
        ["Desk Lamp", "40", "35", "1400"],
    ],
}

_WORD_RE = re.compile(r"[a-z0-9]+(?:[-'.][a-z0-9]+)*")


def normalize_text(value: str) -> str:
    value = unicodedata.normalize("NFKC", value or "").lower().replace("’", "'").replace("‘", "'")
    value = re.sub(r"\s+", " ", value)
    return value.strip()


def tokens(value: str) -> list[str]:
    return _WORD_RE.findall(normalize_text(value))


def levenshtein(seq_a: list[str], seq_b: list[str]) -> int:
    if len(seq_a) < len(seq_b):
        seq_a, seq_b = seq_b, seq_a
    previous = list(range(len(seq_b) + 1))
    for i, item_a in enumerate(seq_a, start=1):
        current = [i]
        for j, item_b in enumerate(seq_b, start=1):
            cost = 0 if item_a == item_b else 1
            current.append(min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + cost))
        previous = current
    return previous[-1]


def text_metrics(expected: str, actual: str, lines: list[OCRLine] | None = None) -> dict:
    exp_words = tokens(expected)
    act_words = tokens(actual)
    word_errors = levenshtein(exp_words, act_words)
    exp_chars = normalize_text(expected).replace(" ", "")
    act_chars = normalize_text(actual).replace(" ", "")
    char_errors = levenshtein(list(exp_chars), list(act_chars))
    metrics: dict = {
        "expected_words": len(exp_words),
        "recognized_words": len(act_words),
        "word_errors": word_errors,
        "word_accuracy_pct": round(max(0.0, 1.0 - word_errors / max(1, len(exp_words))) * 100, 1),
        "char_accuracy_pct": round(max(0.0, 1.0 - char_errors / max(1, len(exp_chars))) * 100, 1),
    }
    if lines is not None:
        avg, low_ratio = confidence_stats(lines)
        metrics.update(
            {
                "confidence_avg_pct": round(avg * 100, 1),
                "low_conf_line_ratio_pct": round(low_ratio * 100, 1),
                "regions": len(lines),
            }
        )
    return metrics


def table_metrics(expected: list[list[str]], actual: list[list[str]] | None) -> dict:
    rows = actual or []
    exp_cells = [cell for row in expected for cell in row]
    # Pad/truncate to expected shape for an honest per-cell comparison.
    correct = 0
    details: list[dict] = []
    for r, exp_row in enumerate(expected):
        act_row = rows[r] if r < len(rows) else []
        for c, exp_cell in enumerate(exp_row):
            act_cell = str(act_row[c]).strip() if c < len(act_row) else ""
            ok = normalize_text(act_cell) == normalize_text(exp_cell)
            correct += int(ok)
            details.append({"row": r, "col": c, "expected": exp_cell, "actual": act_cell, "match": ok})
    shape_ok = len(rows) == len(expected) and all(
        len(rows[r]) == len(expected[r]) for r in range(min(len(rows), len(expected)))
    )
    non_empty_actual = sum(1 for row in rows for cell in row if str(cell).strip())
    return {
        "expected_cells": len(exp_cells),
        "non_empty_cells": non_empty_actual,
        "cell_accuracy_pct": round(correct / max(1, len(exp_cells)) * 100, 1),
        "shape_ok": shape_ok,
        "actual_rows": len(rows),
        "actual_cols": max((len(row) for row in rows), default=0),
        "mismatches": [d for d in details if not d["match"]],
    }
