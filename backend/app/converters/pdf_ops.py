"""PDF conversion handlers built on PyMuPDF, python-docx, OpenPyXL and Pillow."""
from __future__ import annotations

import io
import re
from collections import Counter
from pathlib import Path

from app.converters.cell_values import parse_cell_scalar
from app.converters.common import ConversionContext, ConversionError
from app.services.grammar import correct_docx_file, correct_plain_text, correct_xlsx_file, write_text_file

_BULLET_RE = re.compile(r"^([•●▪◦‣·\-*])\s+")
_NUMBER_RE = re.compile(r"^(\d{1,3}[.)])\s+")
_LOW_VALUE_CHARS = {"\u200b", "\ufeff"}


def _clean_text(text: str) -> str:
    for ch in _LOW_VALUE_CHARS:
        text = text.replace(ch, "")
    return text.replace("\x00", "").strip()


def _open_pdf(path: Path):
    import fitz

    try:
        doc = fitz.open(str(path))
    except Exception as exc:
        raise ConversionError("The PDF could not be opened. It may be corrupted.") from exc
    if doc.needs_pass:
        doc.close()
        raise ConversionError("This PDF is password-protected. Remove the password and try again.")
    if doc.page_count < 1:
        doc.close()
        raise ConversionError("The PDF contains no pages.")
    return fitz, doc


def _add_table_to_docx(doc, rows: list[list[str]]) -> None:
    cols = max((len(r) for r in rows), default=0)
    if cols == 0:
        return
    table = doc.add_table(rows=len(rows), cols=cols)
    try:
        table.style = "Table Grid"
    except KeyError:
        pass
    for r_idx, row in enumerate(rows):
        for c_idx in range(cols):
            value = row[c_idx] if c_idx < len(row) else ""
            cell = table.cell(r_idx, c_idx)
            cell.text = ""
            paragraph = cell.paragraphs[0]
            first = True
            for line in (value or "").split("\n"):
                if not first:
                    paragraph.add_run().add_break()
                paragraph.add_run(line)
                first = False
    # Word requires a paragraph after a trailing table; also adds breathing room.
    doc.add_paragraph()


# --------------------------------------------------------------------------- PDF -> DOCX


def pdf_to_docx(ctx: ConversionContext) -> Path:
    fitz, pdf = _open_pdf(ctx.source_path)
    try:
        from docx import Document
        from docx.enum.section import WD_ORIENT, WD_SECTION
        from docx.enum.text import WD_ALIGN_PARAGRAPH
        from docx.shared import Inches, Pt

        page_count = pdf.page_count
        ctx.progress(15, "Analysing PDF structure")

        # Load text dictionaries once per page and compute the dominant body font size.
        pages: list[tuple[object, dict, list[dict]]] = []
        size_counter: Counter[float] = Counter()
        for pno in range(page_count):
            page = pdf[pno]
            data = page.get_text("dict")
            table_infos: list[dict] = []
            try:
                finder = page.find_tables()
                for table in getattr(finder, "tables", []):
                    try:
                        raw_rows = table.extract()
                    except Exception:
                        continue
                    if not raw_rows:
                        continue
                    rows = [[_clean_text(str(cell)) if cell is not None else "" for cell in row] for row in raw_rows]
                    if all(all(cell == "" for cell in row) for row in rows):
                        continue
                    table_infos.append({"bbox": fitz.Rect(table.bbox), "rows": rows})
            except Exception:
                table_infos = []
            pages.append((page, data, table_infos))
            for block in data.get("blocks", []):
                if block.get("type") != 0:
                    continue
                for line in block.get("lines", []):
                    for span in line.get("spans", []):
                        if span.get("text", "").strip():
                            size_counter[round(float(span.get("size", 11.0)) * 2) / 2] += len(span["text"].strip())
        body_size = size_counter.most_common(1)[0][0] if size_counter else 11.0

        out_doc = Document()
        normal = out_doc.styles["Normal"]
        normal.font.name = "Calibri"
        normal.font.size = Pt(11)
        out_doc.core_properties.title = ctx.source_path.stem

        counts = {"text": 0, "tables": 0, "images": 0}
        last_reported = -10

        for pno, (page, data, table_infos) in enumerate(pages):
            page_rect = page.rect
            landscape = page_rect.width > page_rect.height
            if pno == 0:
                section = out_doc.sections[0]
            else:
                section = out_doc.add_section(WD_SECTION.NEW_PAGE)
            section.orientation = WD_ORIENT.LANDSCAPE if landscape else WD_ORIENT.PORTRAIT
            section.page_width = Inches(page_rect.width / 72.0)
            section.page_height = Inches(page_rect.height / 72.0)
            section.left_margin = section.right_margin = Inches(0.7)
            section.top_margin = section.bottom_margin = Inches(0.7)
            max_content_width = section.page_width - section.left_margin - section.right_margin

            text_items: list[dict] = []
            for block in data.get("blocks", []):
                bbox = fitz.Rect(block.get("bbox", (0, 0, 0, 0)))
                center = fitz.Point((bbox.x0 + bbox.x1) / 2.0, (bbox.y0 + bbox.y1) / 2.0)
                if any(center in info["bbox"] for info in table_infos):
                    continue
                if block.get("type") == 0:
                    lines: list[list[dict]] = []
                    for line in block.get("lines", []):
                        spans = [s for s in line.get("spans", []) if _clean_text(s.get("text", ""))]
                        if spans:
                            lines.append(spans)
                    if not lines:
                        continue
                    block_text = "\n".join(
                        "".join(s.get("text", "") for s in spans).strip() for spans in lines
                    ).strip()
                    if not _clean_text(block_text):
                        continue
                    spans_all = [s for spans in lines for s in spans]
                    total_chars = max(1, sum(len(s.get("text", "")) for s in spans_all))
                    max_size = max(float(s.get("size", body_size)) for s in spans_all)
                    bold_chars = sum(
                        len(s.get("text", "")) for s in spans_all if int(s.get("flags", 0)) & 16
                    )
                    text_items.append(
                        {
                            "type": "text",
                            "bbox": bbox,
                            "lines": lines,
                            "text": block_text,
                            "max_size": max_size,
                            "bold_ratio": bold_chars / total_chars,
                        }
                    )
                elif block.get("type") == 1:
                    image_bytes = block.get("image")
                    if image_bytes:
                        text_items.append({"type": "image", "bbox": bbox, "image": image_bytes})

            if text_items:
                min_x0 = min(item["bbox"].x0 for item in text_items)
                max_x1 = max(item["bbox"].x1 for item in text_items)
            else:
                min_x0, max_x1 = 0.0, float(page_rect.width)
            content_width = max(1.0, max_x1 - min_x0)
            content_mid = (min_x0 + max_x1) / 2.0

            def alignment_for(bbox):
                block_width = max(1.0, bbox.width)
                block_mid = (bbox.x0 + bbox.x1) / 2.0
                if block_width < content_width * 0.78 and abs(block_mid - content_mid) < content_width * 0.08:
                    return WD_ALIGN_PARAGRAPH.CENTER
                if abs(bbox.x1 - max_x1) < content_width * 0.06 and (bbox.x0 - min_x0) > content_width * 0.30:
                    return WD_ALIGN_PARAGRAPH.RIGHT
                return WD_ALIGN_PARAGRAPH.LEFT

            items: list[dict] = []
            for info in table_infos:
                items.append(
                    {
                        "kind": "table",
                        "y": float(info["bbox"].y0),
                        "x": float(info["bbox"].x0),
                        "rows": info["rows"],
                    }
                )
            for item in text_items:
                items.append(
                    {"kind": item["type"], "y": float(item["bbox"].y0), "x": float(item["bbox"].x0), "item": item}
                )
            items.sort(key=lambda it: (round(it["y"], 1), round(it["x"], 1)))

            for entry in items:
                if entry["kind"] == "table":
                    _add_table_to_docx(out_doc, entry["rows"])
                    counts["tables"] += 1
                    continue
                item = entry["item"]
                bbox = item["bbox"]
                if entry["kind"] == "image":
                    try:
                        from PIL import Image as PILImage

                        probe = io.BytesIO(item["image"])
                        with PILImage.open(probe) as im:
                            im.verify()
                        probe.seek(0)
                        natural_width = max(bbox.width / 72.0, 0.35)
                        width = min(natural_width, max(0.5, max_content_width.inches - 0.05))
                        paragraph = out_doc.add_paragraph()
                        paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
                        paragraph.add_run().add_picture(io.BytesIO(item["image"]), width=Inches(width))
                        counts["images"] += 1
                    except Exception:
                        # Unsupported image encoding inside PDF: skip gracefully.
                        continue
                    continue

                # Text block
                line_strings = [
                    _clean_text("".join(s.get("text", "") for s in spans)) for spans in item["lines"]
                ]
                line_strings = [line for line in line_strings if line]
                if not line_strings:
                    continue
                plain = " ".join(line_strings).strip()
                max_size = item["max_size"]
                is_heading = (max_size >= body_size * 1.18 and len(plain) <= 220) or (
                    pno == 0
                    and item["bold_ratio"] > 0.85
                    and 4 <= len(plain) <= 100
                    and max_size >= body_size * 1.04
                )
                align = alignment_for(bbox)
                if is_heading:
                    level = 1 if max_size >= body_size * 1.55 else 2
                    heading_text = _BULLET_RE.sub("", plain)
                    heading_text = _NUMBER_RE.sub("", heading_text) if len(heading_text) < 80 else heading_text
                    out_doc.add_heading(_clean_text(heading_text), level=level)
                    counts["text"] += 1
                    continue
                list_matches = [_BULLET_RE.match(line) or _NUMBER_RE.match(line) for line in line_strings]
                if all(m is not None for m in list_matches):
                    for line, match in zip(line_strings, list_matches):
                        style = "List Number" if _NUMBER_RE.match(line) else "List Bullet"
                        content = _clean_text(line[match.end() :] if match else line)
                        if not content:
                            continue
                        paragraph = out_doc.add_paragraph(content, style=style)
                        paragraph.alignment = align
                        counts["text"] += 1
                    continue
                paragraph = out_doc.add_paragraph()
                paragraph.alignment = align
                # Preserve inline bold/italic and relative font sizes from spans.
                first_run = True
                for line_idx, spans in enumerate(item["lines"]):
                    if line_idx > 0:
                        paragraph.add_run(" ")
                    for span in spans:
                        span_text = _clean_text(span.get("text", ""))
                        if not span_text:
                            continue
                        run = paragraph.add_run(span_text)
                        flags = int(span.get("flags", 0))
                        if flags & 16:
                            run.bold = True
                        if flags & 2:
                            run.italic = True
                        size = float(span.get("size", body_size))
                        if 4.0 <= size <= 72.0:
                            run.font.size = Pt(round(size * 2) / 2)
                        first_run = False
                counts["text"] += 1

            pct = 20 + int(50 * (pno + 1) / page_count)
            if pct - last_reported >= 4 or pno == page_count - 1:
                ctx.progress(pct, f"Reconstructing page {pno + 1} of {page_count}")
                last_reported = pct

        if counts["text"] == 0 and counts["tables"] == 0 and counts["images"] == 0:
            raise ConversionError(
                "No extractable text, tables or images were found in this PDF. "
                "It is likely a scanned document; convert its pages to images and use the image OCR routes."
            )

        out_path = ctx.workdir / "pdf_reconstructed.docx"
        out_doc.save(str(out_path))
        if ctx.grammar:
            ctx.progress(75, "Correcting grammar with AI")
            segments = correct_docx_file(out_path)
            if segments == 0:
                ctx.warn("No editable text was found for grammar correction; the document was converted unchanged.")
        ctx.progress(88, "Validating generated DOCX")
        return out_path
    finally:
        pdf.close()


# --------------------------------------------------------------------------- PDF -> TXT


def pdf_to_txt(ctx: ConversionContext) -> Path:
    fitz, pdf = _open_pdf(ctx.source_path)
    try:
        ctx.progress(20, "Extracting text from PDF")
        parts: list[str] = []
        for pno in range(pdf.page_count):
            text = _clean_text(pdf[pno].get_text("text"))
            if text:
                parts.append(text)
        full_text = "\n\n".join(parts).strip()
        if not full_text:
            raise ConversionError(
                "No extractable text was found in this PDF. It has no text layer (scanned images); "
                "export its pages as images and use the image OCR routes."
            )
        if ctx.grammar:
            ctx.progress(55, "Correcting grammar with AI")
            full_text = correct_plain_text(full_text)
        out_path = ctx.workdir / "pdf_text.txt"
        write_text_file(out_path, full_text + "\n")
        ctx.progress(88, "Validating generated text")
        return out_path
    finally:
        pdf.close()


# --------------------------------------------------------------------------- PDF -> XLSX


def pdf_to_xlsx(ctx: ConversionContext) -> Path:
    fitz, pdf = _open_pdf(ctx.source_path)
    try:
        from openpyxl import Workbook
        from openpyxl.styles import Alignment
        from openpyxl.utils import get_column_letter

        ctx.progress(20, "Detecting tables in PDF")
        wb = Workbook()
        wb.remove(wb.active)
        table_count = 0
        for pno in range(pdf.page_count):
            page = pdf[pno]
            try:
                finder = page.find_tables()
                tables = getattr(finder, "tables", [])
            except Exception:
                tables = []
            local_index = 0
            for table in tables:
                try:
                    raw_rows = table.extract()
                except Exception:
                    continue
                if not raw_rows:
                    continue
                rows = [
                    [(_clean_text(str(cell)) if cell is not None else "") for cell in row] for row in raw_rows
                ]
                if all(all(cell == "" for cell in row) for row in rows):
                    continue
                local_index += 1
                table_count += 1
                title = f"P{pno + 1} Table {local_index}"[:31]
                ws = wb.create_sheet(title=title)
                widths: dict[int, int] = {}
                for r_idx, row in enumerate(rows, start=1):
                    for c_idx, text in enumerate(row, start=1):
                        if text == "":
                            continue
                        value = parse_cell_scalar(text)
                        cell = ws.cell(row=r_idx, column=c_idx, value=value)
                        if isinstance(value, str):
                            cell.data_type = "s"
                            if len(value) > 40:
                                cell.alignment = Alignment(wrap_text=True, vertical="top")
                            widths[c_idx] = min(max(widths.get(c_idx, 10), len(value) + 2), 48)
                        else:
                            widths[c_idx] = max(widths.get(c_idx, 10), len(str(value)) + 2)
                for c_idx, width in widths.items():
                    ws.column_dimensions[get_column_letter(c_idx)].width = width
            ctx.progress(25 + int(50 * (pno + 1) / pdf.page_count), f"Scanning page {pno + 1} of {pdf.page_count}")
        if table_count == 0:
            raise ConversionError(
                "No tables were detected in this PDF. PyMuPDF only recognises ruled or clearly aligned tables. "
                "For scanned documents, convert pages to images and use image-to-XLSX OCR."
            )
        out_path = ctx.workdir / "pdf_tables.xlsx"
        wb.save(str(out_path))
        if ctx.grammar:
            ctx.progress(70, "Correcting text cells with AI")
            correct_xlsx_file(out_path)
            ctx.warn(
                "AI grammar correction only edits natural-language text cells; numbers, formulas and dates are untouched. "
                "The workbook was rewritten with openpyxl."
            )
        ctx.warn("One worksheet was created for each detected table; text outside tables is not included.")
        ctx.progress(88, "Validating generated workbook")
        return out_path
    finally:
        pdf.close()


# --------------------------------------------------------------------------- PDF -> image


def pdf_to_image(ctx: ConversionContext) -> Path:
    fitz, pdf = _open_pdf(ctx.source_path)
    try:
        if pdf.page_count != 1:
            raise ConversionError(
                f"This PDF has {pdf.page_count} pages. Image output supports single-page PDFs only. "
                "Convert to DOCX or TXT, or split the PDF first."
            )
        ctx.progress(35, "Rasterising PDF page")
        page = pdf[0]
        pix = page.get_pixmap(dpi=180, alpha=False)
        png_bytes = pix.tobytes("png")
        out_path = ctx.workdir / f"pdf_page.{ctx.dst_format}"
        if ctx.dst_format == "png":
            out_path.write_bytes(png_bytes)
        else:
            from PIL import Image

            with Image.open(io.BytesIO(png_bytes)) as img:
                rgb = img.convert("RGB")
                if ctx.dst_format == "jpg":
                    rgb.save(str(out_path), "JPEG", quality=92, optimize=True)
                elif ctx.dst_format == "webp":
                    rgb.save(str(out_path), "WEBP", quality=92)
                else:
                    raise ConversionError("Unsupported image output format.")
        ctx.progress(85, "Validating generated image")
        return out_path
    finally:
        pdf.close()
