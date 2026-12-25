"""Presentation conversions: PPTX/PPT/ODP to PDF, editable formats, text and DOCX."""
from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

from docx import Document
from docx.shared import Pt
from pptx import Presentation

from app.converters.common import ConversionContext, ConversionError
from app.converters.office_ops import lo_step
from app.services.grammar import correct_pptx_file, grammar_service, write_text_file

_BULLET_PREFIXES = ("• ", "● ", "▪ ", "◦ ", "‣ ", "· ", "– ", "- ", "* ")


def _clean_pptx_text(text: str) -> str:
    cleaned = text.replace("\x0b", " ").strip()
    for prefix in _BULLET_PREFIXES:
        if cleaned.startswith(prefix):
            return cleaned[len(prefix) :].strip()
    return cleaned


def _obtain_pptx(ctx: ConversionContext) -> Path:
    if ctx.src_format == "pptx":
        step_dir = ctx.new_step_dir("editable")
        path = step_dir / "source_copy.pptx"
        shutil.copyfile(ctx.source_path, path)
        return path
    ctx.progress(20, "Normalising presentation with LibreOffice")
    return lo_step(ctx, ctx.source_path, ctx.src_format, "pptx", "normalise")


def extract_pptx_slides(pptx_path: Path) -> list[dict[str, Any]]:
    try:
        prs = Presentation(str(pptx_path))
    except Exception as exc:
        raise ConversionError("The presentation could not be opened for text extraction.") from exc
    slides: list[dict[str, Any]] = []
    for number, slide in enumerate(prs.slides, start=1):
        title_shape = slide.shapes.title
        title_shape_id = title_shape.shape_id if title_shape is not None else None
        title = ""
        if title_shape is not None and getattr(title_shape, "has_text_frame", False):
            parts = [_clean_pptx_text(p.text) for p in title_shape.text_frame.paragraphs]
            title = " ".join(part for part in parts if part).strip()
        shapes = list(slide.shapes)
        shapes.sort(key=lambda sh: (int(getattr(sh, "top", 0) or 0), int(getattr(sh, "left", 0) or 0)))
        paragraphs: list[dict[str, Any]] = []
        tables: list[list[list[str]]] = []
        for shape in shapes:
            if title_shape_id is not None and shape.shape_id == title_shape_id:
                continue
            if getattr(shape, "has_text_frame", False) and shape.has_text_frame:
                for paragraph in shape.text_frame.paragraphs:
                    text = _clean_pptx_text(paragraph.text)
                    if text:
                        paragraphs.append({"text": text, "level": int(paragraph.level or 0)})
            if getattr(shape, "has_table", False) and shape.has_table:
                rows: list[list[str]] = []
                for row in shape.table.rows:
                    rows.append([_clean_pptx_text(cell.text) for cell in row.cells])
                if rows:
                    tables.append(rows)
        slides.append({"number": number, "title": title, "paragraphs": paragraphs, "tables": tables})
    return slides


def _slides_have_content(slides: list[dict[str, Any]]) -> bool:
    for slide in slides:
        if slide["title"] or slide["paragraphs"] or slide["tables"]:
            return True
    return False


def _correct_slides(slides: list[dict[str, Any]]) -> None:
    """Correct slide titles, text paragraphs and table cells in place."""
    refs: list[tuple[dict[str, Any], str, Any]] = []
    texts: list[str] = []
    for slide in slides:
        if slide["title"]:
            refs.append((slide, "title", None))
            texts.append(slide["title"])
        for i, paragraph in enumerate(slide["paragraphs"]):
            refs.append((slide, "paragraph", i))
            texts.append(paragraph["text"])
        for t_idx, table in enumerate(slide["tables"]):
            for r_idx, row in enumerate(table):
                for c_idx, cell in enumerate(row):
                    refs.append((slide, "table_cell", (t_idx, r_idx, c_idx)))
                    texts.append(cell)
    if not texts:
        return
    corrected = grammar_service.correct_texts(texts, label="presentation")
    for (slide, kind, ref), new_text in zip(refs, corrected):
        if kind == "title":
            slide["title"] = new_text
        elif kind == "paragraph":
            slide["paragraphs"][ref]["text"] = new_text
        else:
            t_idx, r_idx, c_idx = ref
            slide["tables"][t_idx][r_idx][c_idx] = new_text


def _build_txt(slides: list[dict[str, Any]], out_path: Path) -> None:
    lines: list[str] = []
    for slide in slides:
        header = f"Slide {slide['number']}"
        if slide["title"]:
            header += f": {slide['title']}"
        lines.append(header)
        lines.append("")
        for paragraph in slide["paragraphs"]:
            indent = "  " * min(paragraph["level"], 6)
            lines.append(f"{indent}{paragraph['text']}")
        if slide["tables"]:
            if slide["paragraphs"]:
                lines.append("")
            for row in slide["tables"]:
                lines.append(" | ".join(row))
        lines.append("")
    write_text_file(out_path, "\n".join(lines).rstrip() + "\n")


def _set_cell_text(cell: Any, text: str) -> None:
    cell.text = ""
    paragraph = cell.paragraphs[0]
    run = paragraph.add_run(text)
    run.font.size = Pt(10)


def _build_docx(slides: list[dict[str, Any]], out_path: Path) -> None:
    doc = Document()
    for slide in slides:
        heading = f"Slide {slide['number']}"
        if slide["title"]:
            heading += f": {slide['title']}"
        doc.add_heading(heading, level=1)
        for paragraph in slide["paragraphs"]:
            style = "List Bullet" if paragraph["level"] <= 0 else (
                "List Bullet 2" if paragraph["level"] == 1 else "List Bullet 3"
            )
            doc.add_paragraph(paragraph["text"], style=style)
        for table in slide["tables"]:
            cols = max((len(row) for row in table), default=0)
            if cols == 0:
                continue
            docx_table = doc.add_table(rows=len(table), cols=cols)
            docx_table.style = "Table Grid"
            for r_idx, row in enumerate(table):
                for c_idx in range(cols):
                    value = row[c_idx] if c_idx < len(row) else ""
                    _set_cell_text(docx_table.cell(r_idx, c_idx), value)
            doc.add_paragraph()
    doc.save(str(out_path))


def _presentation_to_textual(ctx: ConversionContext, as_docx: bool) -> Path:
    pptx_path = _obtain_pptx(ctx)
    ctx.progress(45, "Extracting slide text")
    slides = extract_pptx_slides(pptx_path)
    if not _slides_have_content(slides):
        raise ConversionError(
            "No text content was found in this presentation. It may contain only images or graphics."
        )
    if ctx.grammar:
        ctx.progress(55, "Correcting grammar with AI")
        _correct_slides(slides)
    ctx.progress(80, "Building output document")
    if as_docx:
        out_path = ctx.workdir / "presentation_outline.docx"
        _build_docx(slides, out_path)
    else:
        out_path = ctx.workdir / "presentation_text.txt"
        _build_txt(slides, out_path)
    return out_path


def presentation_to_text(ctx: ConversionContext) -> Path:
    if ctx.dst_format != "txt":
        raise ConversionError("Internal route mismatch for presentation text export.")
    return _presentation_to_textual(ctx, as_docx=False)


def presentation_to_docx(ctx: ConversionContext) -> Path:
    if ctx.dst_format != "docx":
        raise ConversionError("Internal route mismatch for presentation outline export.")
    return _presentation_to_textual(ctx, as_docx=True)


def presentation_to_pptx(ctx: ConversionContext) -> Path:
    # Routes: ppt -> pptx, odp -> pptx
    pptx_path = lo_step(ctx, ctx.source_path, ctx.src_format, "pptx", "convert")
    if ctx.grammar:
        ctx.progress(55, "Correcting grammar with AI")
        correct_pptx_file(pptx_path)
    ctx.progress(85, "Validating generated presentation")
    return pptx_path


def presentation_to_odp(ctx: ConversionContext) -> Path:
    # Routes: pptx -> odp, ppt -> odp
    if ctx.src_format == "pptx":
        if not ctx.grammar:
            ctx.progress(35, "Converting presentation with LibreOffice")
            out = lo_step(ctx, ctx.source_path, "pptx", "odp", "convert")
            ctx.progress(85, "Validating generated presentation")
            return out
        step_dir = ctx.new_step_dir("editable")
        pptx_path = step_dir / "corrected.pptx"
        shutil.copyfile(ctx.source_path, pptx_path)
    else:
        ctx.progress(25, "Normalising presentation with LibreOffice")
        pptx_path = lo_step(ctx, ctx.source_path, ctx.src_format, "pptx", "normalise")
    if ctx.grammar:
        ctx.progress(55, "Correcting grammar with AI")
        correct_pptx_file(pptx_path)
    ctx.progress(75, "Converting to ODP with LibreOffice")
    out = lo_step(ctx, pptx_path, "pptx", "odp", "convert_odp")
    ctx.progress(85, "Validating generated presentation")
    return out
