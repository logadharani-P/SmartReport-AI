"""Spreadsheet conversions (XLSX/XLS/ODS/CSV) with real cell-level processing."""
from __future__ import annotations

import csv
import io
import math
import shutil
from datetime import date, datetime, time
from pathlib import Path

from openpyxl import Workbook, load_workbook
from openpyxl.utils import get_column_letter

from app.converters.cell_values import parse_cell_scalar
from app.converters.common import ConversionContext, ConversionError
from app.converters.office_ops import lo_step
from app.services.grammar import correct_xlsx_file

MAX_CSV_ROWS = 100_000
MAX_CELL_CHARS = 32_767  # Excel cell limit


# --------------------------------------------------------------------------- CSV helpers


def _decode_text(path: Path) -> str:
    raw = path.read_bytes()
    for encoding in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise ConversionError("The CSV file could not be decoded as text.")


def read_csv_rows(path: Path) -> list[list[str]]:
    text = _decode_text(path)
    if "\x00" in text:
        raise ConversionError("The CSV file contains binary data and cannot be parsed as text.")
    sample = text[:8192]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    reader = csv.reader(io.StringIO(text, newline=""), dialect)
    rows: list[list[str]] = []
    try:
        for row in reader:
            if len(rows) >= MAX_CSV_ROWS:
                raise ConversionError(
                    f"The CSV file has more than {MAX_CSV_ROWS:,} rows, which exceeds the converter's safe limit."
                )
            rows.append(row)
    except csv.Error as exc:
        raise ConversionError("The CSV file could not be parsed; it may be malformed.") from exc
    while rows and all((cell or "").strip() == "" for cell in rows[-1]):
        rows.pop()
    if not rows or all(all((cell or "").strip() == "" for cell in row) for row in rows):
        raise ConversionError("The CSV file contains no data rows.")
    return rows


def csv_to_xlsx(csv_path: Path, out_path: Path) -> int:
    rows = read_csv_rows(csv_path)
    wb = Workbook()
    ws = wb.active
    ws.title = "Sheet1"
    max_cols = 0
    col_widths: dict[int, int] = {}
    for r_idx, row in enumerate(rows, start=1):
        max_cols = max(max_cols, len(row))
        for c_idx, raw in enumerate(row, start=1):
            if raw is None:
                value: object = None
            else:
                if len(raw) > MAX_CELL_CHARS:
                    raise ConversionError(
                        f"A CSV cell in row {r_idx} exceeds Excel's {MAX_CELL_CHARS:,}-character cell limit."
                    )
                value = parse_cell_scalar(raw)
            cell = ws.cell(row=r_idx, column=c_idx, value=value)
            if isinstance(value, str):
                # Never let imported text become an executable spreadsheet formula.
                cell.data_type = "s"
                col_widths[c_idx] = min(max(col_widths.get(c_idx, 8), len(value) + 2), 60)
            elif value is not None:
                text_len = len(str(value)) + 2
                col_widths[c_idx] = min(max(col_widths.get(c_idx, 8), text_len), 60)
    for c_idx, width in col_widths.items():
        if c_idx <= 64:
            ws.column_dimensions[get_column_letter(c_idx)].width = width
    out_path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(str(out_path))
    return len(rows)


def _format_csv_value(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, datetime):
        return value.isoformat(sep=" ")
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, time):
        return value.isoformat()
    if isinstance(value, float):
        if math.isnan(value) or math.isinf(value):
            return ""
        return format(value, ".15g")
    return str(value)


def export_xlsx_to_csv(xlsx_path: Path, out_path: Path) -> tuple[int, bool]:
    """Export the active worksheet to CSV. Returns (row_count, used_formula_text_fallback)."""
    try:
        wb_values = load_workbook(str(xlsx_path), data_only=True)
    except Exception as exc:
        raise ConversionError("The workbook could not be read for CSV export.") from exc
    ws = wb_values.active
    if ws is None:
        raise ConversionError("The workbook has no active worksheet to export.")
    max_row, max_col = ws.max_row, ws.max_column
    if not max_row or not max_col:
        raise ConversionError("The active worksheet is empty; there is nothing to export as CSV.")
    wb_formula = None
    rows_out: list[list[str]] = []
    used_formula_fallback = False
    for r in range(1, max_row + 1):
        row_vals: list[str] = []
        for c in range(1, max_col + 1):
            cell = ws.cell(row=r, column=c)
            value = cell.value
            if value is None:
                # Formula with no cached result: inspect the formula workbook.
                if wb_formula is None:
                    try:
                        wb_formula = load_workbook(str(xlsx_path), data_only=False)
                    except Exception:
                        wb_formula = None
                if wb_formula is not None and wb_formula.active is not None:
                    formula_cell = wb_formula.active.cell(row=r, column=c)
                    if formula_cell.data_type == "f" and isinstance(formula_cell.value, str):
                        value = formula_cell.value
                        used_formula_fallback = True
            row_vals.append(_format_csv_value(value))
        rows_out.append(row_vals)
    # Trim trailing empty rows and columns.
    while rows_out and all(v == "" for v in rows_out[-1]):
        rows_out.pop()
    if not rows_out:
        raise ConversionError("The active worksheet is empty; there is nothing to export as CSV.")
    last_col = 0
    for row_vals in rows_out:
        for i in range(len(row_vals), 0, -1):
            if row_vals[i - 1] != "":
                last_col = max(last_col, i)
                break
    if last_col == 0:
        raise ConversionError("The active worksheet is empty; there is nothing to export as CSV.")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        for row_vals in rows_out:
            writer.writerow(row_vals[:last_col])
    return len(rows_out), used_formula_fallback


def _grammar_warning(ctx: ConversionContext) -> None:
    ctx.warn(
        "AI grammar correction rewrote the workbook with openpyxl; charts, pivot tables, macros "
        "and embedded images may not be preserved in the corrected output."
    )


# --------------------------------------------------------------------------- handlers


def spreadsheet_to_csv(ctx: ConversionContext) -> Path:
    dst = ctx.dst_format  # csv
    out_path = ctx.workdir / "spreadsheet_export.csv"
    if ctx.grammar:
        if ctx.src_format == "xlsx":
            step_dir = ctx.new_step_dir("editable")
            xlsx_path = step_dir / "corrected.xlsx"
            shutil.copyfile(ctx.source_path, xlsx_path)
        else:
            ctx.progress(25, "Normalising workbook with LibreOffice")
            xlsx_path = lo_step(ctx, ctx.source_path, ctx.src_format, "xlsx", "normalise")
        ctx.progress(50, "Correcting text cells with AI")
        correct_xlsx_file(xlsx_path)
        _grammar_warning(ctx)
        ctx.progress(80, "Exporting active worksheet to CSV")
        rows, fallback = export_xlsx_to_csv(xlsx_path, out_path)
    elif ctx.src_format == "xlsx":
        ctx.progress(35, "Reading workbook cells")
        rows, fallback = export_xlsx_to_csv(ctx.source_path, out_path)
    else:
        ctx.progress(30, "Converting with LibreOffice")
        out = lo_step(ctx, ctx.source_path, ctx.src_format, "csv", "csv_export")
        # Normalise the output location.
        shutil.move(str(out), str(out_path))
        fallback = False
        rows = 0
    if fallback:
        ctx.warn(
            "One or more formulas had no cached result; the formula text was exported instead. "
            "Open and re-save the workbook in a spreadsheet application for calculated values."
        )
    ctx.warn("Only the active (first) worksheet was exported to CSV.")
    ctx.progress(88, "Validating generated CSV")
    return out_path


def spreadsheet_to_spreadsheet(ctx: ConversionContext) -> Path:
    src, dst = ctx.src_format, ctx.dst_format
    if src == "csv":
        step_dir = ctx.new_step_dir("csv_import")
        xlsx_path = step_dir / "from_csv.xlsx"
        ctx.progress(30, "Parsing CSV into spreadsheet cells")
        csv_to_xlsx(ctx.source_path, xlsx_path)
        if ctx.grammar:
            ctx.progress(55, "Correcting text cells with AI")
            correct_xlsx_file(xlsx_path)
            _grammar_warning(ctx)
        if dst == "xlsx":
            ctx.progress(85, "Validating generated workbook")
            return xlsx_path
        ctx.progress(75, "Converting workbook to ODS with LibreOffice")
        return lo_step(ctx, xlsx_path, "xlsx", "ods", "convert")

    if src == "xlsx":
        # Only xlsx -> ods reaches here.
        step_dir = ctx.new_step_dir("editable")
        xlsx_path = step_dir / "corrected.xlsx"
        shutil.copyfile(ctx.source_path, xlsx_path)
        if ctx.grammar:
            ctx.progress(45, "Correcting text cells with AI")
            correct_xlsx_file(xlsx_path)
            _grammar_warning(ctx)
        ctx.progress(75, "Converting workbook to ODS with LibreOffice")
        return lo_step(ctx, xlsx_path, "xlsx", "ods", "convert")

    # Legacy XLS or ODS: normalise to XLSX, optionally correct, then convert.
    ctx.progress(25, "Normalising workbook with LibreOffice")
    xlsx_path = lo_step(ctx, ctx.source_path, src, "xlsx", "normalise")
    if ctx.grammar:
        ctx.progress(50, "Correcting text cells with AI")
        correct_xlsx_file(xlsx_path)
        _grammar_warning(ctx)
    if dst == "xlsx":
        ctx.progress(85, "Validating generated workbook")
        return xlsx_path
    ctx.progress(75, "Converting workbook to ODS with LibreOffice")
    return lo_step(ctx, xlsx_path, "xlsx", "ods", "convert")


def spreadsheet_to_pdf(ctx: ConversionContext) -> Path:
    if ctx.src_format == "csv":
        step_dir = ctx.new_step_dir("csv_import")
        xlsx_path = step_dir / "from_csv.xlsx"
        ctx.progress(25, "Parsing CSV into spreadsheet cells")
        csv_to_xlsx(ctx.source_path, xlsx_path)
        ctx.progress(55, "Rendering spreadsheet to PDF with LibreOffice")
        out = lo_step(ctx, xlsx_path, "xlsx", "pdf", "render_pdf")
        ctx.progress(85, "Validating generated PDF")
        return out
    ctx.progress(30, "Rendering spreadsheet to PDF with LibreOffice")
    out = lo_step(ctx, ctx.source_path, ctx.src_format, "pdf", "render_pdf")
    ctx.progress(85, "Validating generated PDF")
    return out
